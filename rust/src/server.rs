//! HTTP/1.1 server: static web client, JSON API and the event stream. One
//! thread per connection, which is plenty for a local terminal.

use crate::market::{self, market, Mode};
use crate::util::*;
use crate::{alpha, bonds, desk, eco, feeds, filings, hub, live, news, options, prefs};
use include_dir::{include_dir, Dir};
use indexmap::IndexMap;
use std::collections::HashMap;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::mpsc::RecvTimeoutError;
use std::sync::{LazyLock, Mutex, OnceLock};
use std::time::{Duration, Instant};

const VERSION: &str = env!("CARGO_PKG_VERSION");
const MAX_STREAM_SYMBOLS: usize = 400;
const MAX_CONNECTIONS: usize = 512;

/// Web folder on disk; None serves the copy built into the binary.
pub static WEB: OnceLock<Option<PathBuf>> = OnceLock::new();
static BUILT_IN: Dir = include_dir!("$CARGO_MANIFEST_DIR/../web");
static START: LazyLock<f64> = LazyLock::new(now);
static REQUESTS: AtomicUsize = AtomicUsize::new(0);

pub fn serve(listener: TcpListener, strict_host: bool) {
    static OPEN: AtomicUsize = AtomicUsize::new(0);
    LazyLock::force(&START);
    for s in listener.incoming() {
        let Ok(s) = s else {
            sleep(0.05); // out of file handles: do not spin
            continue;
        };
        if OPEN.fetch_add(1, Ordering::SeqCst) >= MAX_CONNECTIONS {
            OPEN.fetch_sub(1, Ordering::SeqCst);
            continue; // dropped: closes the socket
        }
        let run = move || {
            let _ = connection(s, strict_host); // an error is a client that left
            OPEN.fetch_sub(1, Ordering::SeqCst);
        };
        if std::thread::Builder::new().spawn(run).is_err() {
            OPEN.fetch_sub(1, Ordering::SeqCst); // out of threads: this client retries
        }
    }
}

/// Socket reads that stop at a deadline, however slowly bytes drip in.
struct Timed {
    socket: TcpStream,
    until: Instant,
}

impl Timed {
    fn allow(&mut self, secs: u64) {
        self.until = Instant::now() + Duration::from_secs(secs);
    }
}

impl Read for Timed {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        let left = self.until.saturating_duration_since(Instant::now());
        if left.is_zero() {
            return Err(std::io::ErrorKind::TimedOut.into());
        }
        self.socket.set_read_timeout(Some(left))?;
        self.socket.read(buf)
    }
}

pub struct Request {
    pub method: String,
    pub path: String,
    pub query: HashMap<String, String>,
    pub headers: HashMap<String, String>,
}

impl Request {
    fn header(&self, k: &str) -> &str {
        self.headers.get(k).map_or("", |s| s.as_str())
    }

    fn q(&self, k: &str) -> &str {
        self.query.get(k).map_or("", |s| s.as_str())
    }

    fn opt(&self, k: &str) -> Option<&str> {
        self.query.get(k).map(|s| s.as_str())
    }

    fn int(&self, k: &str, default: i64) -> i64 {
        self.q(k).trim().parse().unwrap_or(default)
    }

    /// On loopback the Host header is what separates a real local request from
    /// a DNS-rebinding page.
    pub fn local_host(&self) -> bool {
        let h = self.header("host").trim().to_lowercase();
        let name = match h.strip_prefix('[') {
            Some(v6) => v6.split(']').next(),
            None => h.split(':').next(),
        };
        ["localhost", "127.0.0.1", "::1"].contains(&name.unwrap_or(""))
    }

    /// False when a browser says another site sent this: any page can point an
    /// <img> or a form at localhost. curl and scripts send neither header.
    pub fn same_origin(&self) -> bool {
        if !["", "same-origin", "none"].contains(&self.header("sec-fetch-site")) {
            return false;
        }
        let origin = self.header("origin").to_lowercase();
        let host = origin.split_once("://").map_or(origin.as_str(), |x| x.1);
        origin.is_empty() || host == self.header("host").to_lowercase()
    }

    pub fn mutates(&self) -> bool {
        match self.path.as_str() {
            "/api/alerts/add" | "/api/alerts/remove" | "/api/alerts/clear" | "/api/alpha/start" => true,
            "/api/alpha/backtest" | "/api/qull/backtest" => self.q("go") == "1",
            _ => false,
        }
    }
}

pub fn parse_query(q: &str) -> HashMap<String, String> {
    let mut out = HashMap::new();
    for part in q.split('&') {
        let (k, v) = part.split_once('=').unwrap_or((part, ""));
        if !v.is_empty() {
            out.entry(unquote(k, true)).or_insert_with(|| unquote(v, true)); // first wins, blanks dropped
        }
    }
    out
}

/// Request line and headers, capped at 64 KB. None at end of stream.
fn read_head(r: &mut impl BufRead) -> std::io::Result<Option<Request>> {
    let bad = || std::io::Error::other("bad request");
    let mut left = r.take(65_536);
    let mut line = String::new();
    if left.read_line(&mut line)? == 0 {
        return Ok(None);
    }
    let mut parts = line.split_whitespace();
    let (method, target) = (parts.next().ok_or_else(bad)?.to_string(), parts.next().ok_or_else(bad)?.to_string());
    let mut headers = HashMap::new();
    loop {
        line.clear();
        if left.read_line(&mut line)? == 0 {
            return Err(bad()); // cut off, or over the cap
        }
        let l = line.trim_end();
        if l.is_empty() {
            break;
        }
        let (k, v) = l.split_once(':').ok_or_else(bad)?;
        headers.insert(k.to_lowercase(), v.trim().to_string());
    }
    let (path, query) = target.split_once('?').unwrap_or((&target, ""));
    Ok(Some(Request { method, path: path.into(), query: parse_query(query), headers }))
}

fn connection(stream: TcpStream, strict_host: bool) -> std::io::Result<()> {
    stream.set_nodelay(true)?;
    stream.set_write_timeout(Some(Duration::from_secs(30)))?;
    let mut out = stream.try_clone()?;
    let mut input = BufReader::new(Timed { socket: stream, until: Instant::now() });
    loop {
        input.get_mut().allow(15); // idle keep-alive, and the whole request head
        let Some(req) = read_head(&mut input)? else { return Ok(()) };
        let mut close = req.header("connection").eq_ignore_ascii_case("close");
        let refuse = |code, why: &str| Reply::json(code, json!({"error": why}));
        let reply = if strict_host && !req.local_host() {
            close = true;
            refuse(403, "bad host")
        } else if req.method == "POST" {
            // an unread body would be parsed as the next request, so anything
            // rejected before the body is read closes the connection
            match post_body(&req, &mut input) {
                Ok(body) => store_pref(&body),
                Err(r) => {
                    close = true;
                    r
                }
            }
        } else if req.method != "GET" {
            close = true;
            refuse(501, "unsupported method")
        } else if req.path == "/api/stream" {
            return stream_events(&req, &mut out);
        } else {
            let run = std::panic::AssertUnwindSafe(|| if req.path.starts_with("/api/") { api(&req) } else { page(&req.path) });
            std::panic::catch_unwind(run).unwrap_or_else(|_| refuse(500, "internal error"))
        };
        reply.send(&mut out, close)?;
        if close {
            return Ok(());
        }
    }
}

struct Reply {
    code: u16,
    mime: &'static str,
    body: Vec<u8>,
    page: bool,
}

impl Reply {
    fn json(code: u16, v: Value) -> Reply {
        Reply { code, mime: "application/json", body: v.to_string().into_bytes(), page: false }
    }

    fn send(&self, w: &mut impl Write, close: bool) -> std::io::Result<()> {
        let reason = match self.code {
            200 => "OK",
            400 => "Bad Request",
            403 => "Forbidden",
            404 => "Not Found",
            408 => "Request Timeout",
            413 => "Payload Too Large",
            501 => "Not Implemented",
            502 => "Bad Gateway",
            _ => "Internal Server Error",
        };
        let mut h = format!(
            "HTTP/1.1 {} {reason}\r\nServer: BloomClone/{VERSION}\r\nContent-Type: {}\r\nContent-Length: {}\r\nCache-Control: no-store\r\n",
            self.code,
            self.mime,
            self.body.len()
        );
        if self.page {
            // browsers ignore frame-ancestors in a <meta> policy
            h += "Content-Security-Policy: frame-ancestors 'none'\r\nX-Frame-Options: DENY\r\nX-Content-Type-Options: nosniff\r\n";
        }
        if close {
            h += "Connection: close\r\n";
        }
        h += "\r\n";
        w.write_all(&[h.as_bytes(), &self.body].concat())?;
        w.flush()
    }
}

// --- static files ----------------------------------------------------------------

fn mime(path: &str) -> &'static str {
    match path.rsplit('.').next().unwrap_or("") {
        "html" => "text/html; charset=utf-8",
        "css" => "text/css; charset=utf-8",
        "js" | "mjs" => "text/javascript; charset=utf-8",
        "json" => "application/json",
        "svg" => "image/svg+xml",
        "png" => "image/png",
        "ico" => "image/x-icon",
        "woff2" => "font/woff2",
        "txt" => "text/plain",
        "webmanifest" => "application/manifest+json",
        _ => "application/octet-stream",
    }
}

fn page(path: &str) -> Reply {
    let rel = unquote(path, false);
    let rel = rel.trim_start_matches('/');
    let rel = if rel.is_empty() { "index.html" } else { rel };
    let found = match WEB.get().and_then(|w| w.as_ref()) {
        Some(root) => disk_file(root, rel),
        None => BUILT_IN.get_file(rel).map(|f| f.contents().to_vec()).ok_or(404),
    };
    match found {
        Ok(mut body) => {
            if rel.ends_with(".html") {
                // a changing query string keeps the browser from reusing old scripts
                static ASSET: LazyLock<regex::Regex> =
                    LazyLock::new(|| regex::Regex::new(r#"((?:src|href)="(?:js|css)/[^"?]+)""#).unwrap());
                let html = String::from_utf8_lossy(&body).into_owned();
                body = ASSET.replace_all(&html, format!("$1?v={}\"", asset_stamp())).into_owned().into_bytes();
            }
            Reply { code: 200, mime: mime(rel), body, page: true }
        }
        Err(code) => Reply::json(code, json!({"error": if code == 403 { "forbidden" } else { "not found" }})),
    }
}

/// Resolves links and ".." first, then requires the result to be inside web/.
pub fn disk_file(root: &Path, rel: &str) -> Result<Vec<u8>, u16> {
    let root = root.canonicalize().map_err(|_| 404u16)?;
    let mut f = root.join(rel).canonicalize().map_err(|_| 404u16)?;
    if !f.starts_with(&root) {
        return Err(403);
    }
    if f.is_dir() {
        f = f.join("index.html");
    }
    std::fs::read(f).map_err(|_| 404)
}

/// Newest change time under web/js and web/css.
fn asset_stamp() -> u64 {
    let Some(root) = WEB.get().and_then(|w| w.as_ref()) else { return 1 };
    let files = ["js", "css"].iter().flat_map(|d| std::fs::read_dir(root.join(d)).into_iter().flatten().flatten());
    let secs = |e: std::fs::DirEntry| e.metadata().ok()?.modified().ok()?.duration_since(std::time::UNIX_EPOCH).ok();
    files.filter_map(secs).map(|d| d.as_secs()).max().unwrap_or(1)
}

// --- prefs ------------------------------------------------------------------------

fn post_body(req: &Request, input: &mut BufReader<Timed>) -> Result<Vec<u8>, Reply> {
    let refuse = |code, why: &str| Err(Reply::json(code, json!({"error": why})));
    if !req.same_origin() {
        return refuse(403, "cross-site request refused");
    }
    if req.path != "/api/prefs" {
        return refuse(404, "unknown endpoint");
    }
    let len = req.header("content-length");
    let Ok(n) = (if len.is_empty() { Ok(0) } else { len.parse::<usize>() }) else {
        return refuse(400, "bad Content-Length");
    };
    if n > 1_000_000 {
        return refuse(413, "payload too large");
    }
    let mut body = vec![0; n];
    // a client that declares a body and stalls must not pin the thread
    input.get_mut().allow(15);
    if input.read_exact(&mut body).is_err() {
        return refuse(408, "request body timed out");
    }
    Ok(body)
}

fn store_pref(raw: &[u8]) -> Reply {
    let refuse = |why: &str| Reply::json(400, json!({"error": why}));
    let raw = if raw.is_empty() { b"{}" } else { raw };
    let Ok(body) = serde_json::from_slice::<Value>(raw) else { return refuse("invalid JSON body") };
    if !body.is_object() {
        return refuse("JSON object required");
    }
    let key = head(gs(&body, "key"), 40);
    if key.is_empty() {
        return refuse("key required");
    }
    match prefs::set(&key, body["value"].clone()) {
        Ok(true) => Reply::json(200, json!({"ok": true})),
        Ok(false) => Reply::json(500, json!({"error": "could not save to disk"})),
        Err(e) => refuse(&e),
    }
}

// --- event stream --------------------------------------------------------------------

fn stream_events(req: &Request, w: &mut TcpStream) -> std::io::Result<()> {
    // request order matters: the client lists its panel symbols first
    let mut syms: IndexMap<&str, ()> = req.q("symbols").split(',').map(str::trim).filter(|s| !s.is_empty()).map(|s| (s, ())).collect();
    syms.truncate(MAX_STREAM_SYMBOLS);
    let mut syms: Vec<String> = syms.into_keys().map(String::from).collect();
    let (id, rx) = hub::register(&syms);
    syms.sort();
    let mut run = || -> std::io::Result<()> {
        let head = "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-cache\r\nConnection: close\r\n\r\n";
        write!(w, "{head}event: hello\ndata: {}\n\n", json!({"type": "hello", "symbols": syms}))?;
        loop {
            match rx.recv_timeout(Duration::from_secs(5)) {
                Ok(msg) => write!(w, "data: {msg}\n\n")?,
                // a data message: comments never reach the client's watchdog
                Err(RecvTimeoutError::Timeout) => w.write_all(b"data: {\"type\":\"hb\"}\n\n")?,
                Err(RecvTimeoutError::Disconnected) => return Ok(()),
            }
        }
    };
    let r = run();
    hub::unregister(id);
    r
}

// --- API -------------------------------------------------------------------------------

type ApiError = (u16, String);

fn api(req: &Request) -> Reply {
    REQUESTS.fetch_add(1, Ordering::Relaxed);
    if req.mutates() && !req.same_origin() {
        return Reply::json(403, json!({"error": "cross-site request refused"}));
    }
    match route(req) {
        Ok(v) => Reply::json(200, v),
        Err((code, why)) => Reply::json(code, json!({"error": why})),
    }
}

/// A failed upstream is logged here; the client only learns that it failed.
fn upstream(e: String) -> ApiError {
    eprintln!("upstream: {e}");
    (502, "data source unavailable".into())
}

type Cache = LazyLock<Mutex<IndexMap<String, (f64, Value)>>>;

/// Short cache for the crypto tape and book, bounded: keys are client input.
fn cached(c: &Cache, sym: &str, ttl: f64, get: impl FnOnce() -> Option<Res<Value>>) -> Result<Option<Value>, ApiError> {
    if let Some((t, v)) = lock(c).get(sym) {
        if now() - t < ttl {
            return Ok(Some(v.clone()));
        }
    }
    let Some(got) = get() else { return Ok(None) };
    let v = got.map_err(upstream)?;
    let mut c = lock(c);
    while c.len() >= 100 {
        c.shift_remove_index(0);
    }
    c.insert(sym.into(), (now(), v.clone()));
    Ok(Some(v))
}

fn pick(q: &Value, keys: &[&str]) -> Value {
    keys.iter().map(|k| (k.to_string(), q[*k].clone())).collect::<Map<_, _>>().into()
}

/// Every quotable instrument, optionally of one kind.
fn all_quotes(kind: Option<&str>) -> Vec<Value> {
    let mut m = market();
    let syms: Vec<String> = m.uni.values().filter(|i| kind.is_none_or(|k| i.kind == k)).map(|i| i.symbol.clone()).collect();
    syms.iter().filter_map(|s| m.quote(s)).collect()
}

fn route(req: &Request) -> Result<Value, ApiError> {
    static TAPE: Cache = LazyLock::new(Default::default);
    static BOOK: Cache = LazyLock::new(Default::default);
    let live_only = market::mode() == Mode::Live;
    let sym = req.q("symbol");
    let missing = |why: &str| Err((404, why.to_string()));
    Ok(match req.path.as_str() {
        "/api/resolve" => json!({"query": req.q("q"), "matches": market::resolve(req.q("q"))}),
        "/api/quotes" => {
            let mut m = market();
            let mut out = Vec::new();
            for s in req.q("symbols").split(',').map(str::trim).filter(|s| !s.is_empty()).take(400) {
                let pair = code(s);
                if s.ends_with("Curncy") && pair.len() == 6 && pair.is_ascii() && pair[..3] != pair[3..] && !m.uni.contains_key(s) {
                    m.ensure_cross(&pair[..3], &pair[3..]);
                }
                out.extend(m.quote_with(s, req.q("desc") == "1"));
            }
            json!({"quotes": out, "ts": now() as i64})
        }
        "/api/history" => {
            let r = req.q("range").to_uppercase();
            let r = if ["1D", "5D", "1M", "3M", "6M", "1Y", "2Y", "5Y"].contains(&r.as_str()) { r.as_str() } else { "1Y" };
            if !market().uni.contains_key(sym) {
                return missing("unknown symbol");
            }
            market::history(sym, r)
        }
        "/api/most" => {
            let mut q = all_quotes(Some("eq"));
            q.retain(|q| gs(q, "sector") != "ETF");
            q.sort_by(|a, b| gf(b, "volume").partial_cmp(&gf(a, "volume")).unwrap_or(std::cmp::Ordering::Equal));
            q.truncate(30);
            json!({"quotes": q})
        }
        "/api/news" => {
            let sym = req.opt("symbol");
            if live_only {
                let mut items = live::real_news(sym, None).map_err(upstream)?;
                if let Some(s) = sym {
                    items.iter_mut().for_each(|i| i["symbols"] = json!([s])); // RSS carries no tickers
                }
                json!({"items": items, "note": "REAL NEWS — LIVE RSS FEEDS (CNBC · GOOGLE NEWS)", "source": "live"})
            } else {
                json!({"items": news::latest(req.int("limit", 80).clamp(1, 200) as usize, sym)})
            }
        }
        "/api/news_search" => {
            let q = head(req.q("q").trim(), 80);
            if q.is_empty() {
                return Ok(json!({"items": []}));
            }
            json!({"items": live::real_news(None, Some(&q)).map_err(upstream)?, "source": "live"})
        }
        "/api/trades" => match cached(&TAPE, sym, 5.0, || live::tape(sym))? {
            Some(t) => json!({"trades": t, "source": "live"}),
            None => json!({"sim": true, "trades": []}),
        },
        "/api/book" => match cached(&BOOK, sym, 3.0, || live::book(sym))? {
            Some(b) => json!({"book": b, "source": "live"}),
            None => json!({"sim": true, "book": null}),
        },
        "/api/status" => {
            let m = market();
            let (n, real) = (m.uni.len(), m.live_count());
            json!({"instruments": n, "live": real, "sim": n - real, "mode": m.mode.name(), "uptime": (now() - *START) as i64,
                   "version": VERSION, "news": news::count(), "clients": hub::clients(), "session": market::session_info(),
                   "live_only": live_only, "scan": alpha::progress()})
        }
        "/api/screen" => {
            let keys = ["symbol", "name", "kind", "sector", "ccy", "px", "pct", "high", "low", "cap", "pe", "volume", "dy"];
            json!({"rows": all_quotes(req.opt("kind")).iter().map(|q| pick(q, &keys)).collect::<Vec<_>>()})
        }
        "/api/eco" if live_only => json!({"events": [], "burst": false, "disabled": true,
                                          "note": "SIMULATED ECONOMIC CALENDAR DISABLED — LIVE-ONLY MODE"}),
        "/api/eco" => json!({"events": eco::schedule(), "burst": market().burst() > 1.0}),
        "/api/mtge" => desk::mbs_ladder(),
        "/api/wirp" => desk::wirp(),
        "/api/whales" if req.q("view") == "overlap" => filings::overlap(),
        "/api/whales" => match req.opt("fund") {
            Some(f) => filings::whale(f).ok_or_else(|| (404, format!("unknown whale fund: {f}")))?,
            None => filings::whales(),
        },
        "/api/congress" if req.q("view") == "top" => filings::congress_top(req.int("days", 90).clamp(1, 730)),
        "/api/congress" => filings::congress(req.opt("who")),
        "/api/insiders" => filings::insiders(),
        "/api/calendar" => feeds::calendar(req.q("kind"), req.int("days", 7)),
        "/api/movers" => {
            let mut q = all_quotes(Some("eq"));
            let pct = |q: &Value| gf(q, "pct").unwrap_or(0.0);
            q.sort_by(|a, b| pct(b).total_cmp(&pct(a)));
            let row = |q: &Value| pick(q, &["symbol", "name", "px", "chg", "pct", "volume"]);
            let up: Vec<Value> = q.iter().filter(|q| pct(q) > 0.0).take(10).map(row).collect();
            let down: Vec<Value> = q.iter().rev().filter(|q| pct(q) < 0.0).take(10).map(row).collect();
            let syms: Vec<String> = market().uni.values().filter(|i| i.kind != "bond").map(|i| i.symbol.clone()).collect();
            json!({"up": up, "down": down, "symbols": syms})
        }
        "/api/screener_all" => (*feeds::all_stocks("all").map_err(upstream)?).clone(),
        "/api/macro" => feeds::macro_panel(),
        "/api/jobs" => feeds::jobs(req.q("fresh") == "1"),
        "/api/fund" => match filings::fundamentals(sym) {
            Ok(Some(f)) => f,
            Ok(None) => return missing("no as-filed fundamentals (US equities only)"),
            Err(e) => {
                eprintln!("fundamentals {sym}: {e}");
                return Err((502, "fundamentals fetch failed".into()));
            }
        },
        "/api/bonds" => {
            let s = req.q("sector");
            let want = match s.to_uppercase().as_str() {
                "GOVT" => "Government",
                "CORP" => "Corporate",
                "MUNI" => "Municipal",
                _ => s,
            };
            let mut q = all_quotes(Some("bond"));
            q.retain(|q| want.is_empty() || want == "ALL" || gs(q, "sector") == want);
            json!({"bonds": q})
        }
        "/api/bonds/analysis" => bonds::analysis(sym).ok_or_else(|| (404, "unknown bond".to_string()))?,
        "/api/curve" => {
            let curve = live::treasury_curve();
            let base = curve.get("10Y").map_or(&[][..], |b| b.as_slice());
            let at = |t: &str, d: &str| curve.get(t)?.iter().find(|b| b.date() == d).map(|b| b.c);
            let step = (base.len() / 26).max(1);
            let hist: Vec<Value> = base
                .iter()
                .step_by(step)
                .filter(|_| base.len() > 5)
                .map(|b| json!({"date": b.date(), "y": live::TENORS.map(|t| at(t.0, b.date()))}))
                .collect();
            let mut m = market();
            json!({"tenors": live::TENORS.map(|t| t.0), "now": live::TENORS.map(|t| m.px(t.2)), "history": hist,
                   "burst": m.burst() > 1.0})
        }
        "/api/stats" => {
            let (hit, ts) = hub::last_poll();
            let m = market();
            let (n, real) = (m.uni.len(), m.live_count());
            json!({"uptime": (now() - *START) as i64, "ticks": hub::TICKS.load(Ordering::Relaxed),
                   "requests": REQUESTS.load(Ordering::Relaxed), "clients": hub::clients(),
                   "alerts_fired": hub::FIRED.load(Ordering::Relaxed), "news": news::count(), "mode": m.mode.name(),
                   "instruments": n, "live": real, "sim": n - real,
                   "live_poll": {"hit": hit, "ts": ts, "mapped": m.cnbc.len()},
                   "caches": {"md_quote": 0, "md_hist": m.ranges(), "live_hist": live::hist_cached(), "eco_events": eco::count()}})
        }
        "/api/options" => {
            let found = {
                let mut m = market();
                let vol = m.uni.get(sym).filter(|i| i.kind == "eq").map(|i| i.vol);
                vol.and_then(|v| Some((v, m.px(sym)?, m.burst())))
            };
            let Some((vol, px, burst)) = found else { return missing("no option chain for symbol (equities only)") };
            // anchor the surface to realized volatility when real bars exist
            let h = market::history(sym, "3M");
            let c: Vec<f64> = rows(&h, "bars").iter().filter_map(|b| b[4].as_f64()).collect();
            let rets: Vec<f64> = c.windows(2).map(|w| w[1] / w[0] - 1.0).collect();
            let realized = (c.len() >= 30).then(|| {
                let m = rets.iter().sum::<f64>() / rets.len() as f64;
                (rets.iter().map(|x| (x - m).powi(2)).sum::<f64>() / rets.len() as f64 * 252.0).sqrt()
            });
            options::chain(sym, vol, px, burst, realized)
        }
        "/api/alerts" => json!({"alerts": hub::alerts()}),
        "/api/alerts/add" => hub::add_alert(sym, req.q("op"), req.q("px").trim().parse().ok()).map_err(|e| (400, e))?,
        "/api/alerts/remove" => {
            let id = req.int("id", 0);
            json!({"ok": true, "alerts": hub::edit_alerts(|a| a.retain(|x| x["id"].as_i64() != Some(id)))})
        }
        "/api/alerts/clear" => json!({"ok": true, "alerts": hub::edit_alerts(Vec::clear)}),
        "/api/prefs" => match req.q("key") {
            "" => return Err((400, "key required".into())),
            k => json!({"key": k, "value": prefs::get(k)}),
        },
        "/api/alpha" => alpha::state(),
        "/api/alpha/start" => {
            alpha::start(req.q("market"));
            alpha::state()
        }
        "/api/qull" => {
            let mut s = alpha::state();
            s["results"] = s["qull"].clone(); // same shape as /api/alpha
            s
        }
        "/api/qull/bars" => {
            let s = req.q("sym").to_uppercase();
            json!({"symbol": s, "bars": alpha::hover_bars(&s)})
        }
        "/api/qull/backtest" | "/api/alpha/backtest" => {
            let (kind, key) = if req.path.contains("qull") { ("qbt", "qbt") } else { ("backtest", "backtest") };
            if req.q("go") == "1" {
                alpha::start_study(kind);
            }
            json!({key: alpha::study(kind)})
        }
        _ => return missing("unknown endpoint"),
    })
}

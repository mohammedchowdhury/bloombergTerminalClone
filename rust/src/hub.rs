//! Connected stream clients and price alerts.

use crate::market::market;
use crate::prefs;
use crate::util::*;
use std::collections::{HashMap, HashSet};
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
use std::sync::mpsc::{sync_channel, Receiver, SyncSender};
use std::sync::{Arc, Mutex};

pub static TICKS: AtomicUsize = AtomicUsize::new(0);
pub static FIRED: AtomicUsize = AtomicUsize::new(0);
static POLL: Mutex<(usize, f64)> = Mutex::new((0, 0.0));

pub fn note_poll(hit: usize) {
    *lock(&POLL) = (hit, now());
}

pub fn last_poll() -> (usize, i64) {
    let p = lock(&POLL);
    (p.0, p.1 as i64)
}

/// What makes a quote worth re-sending.
type Sig = [Option<f64>; 8];

fn sig(q: &Value) -> Sig {
    let f = |k| gf(q, k);
    // bonds are re-stamped on every read
    let ts = if gs(q, "kind") == "bond" { None } else { f("ts") };
    [f("px"), f("chg"), f("high"), f("low"), f("volume"), f("yhigh"), gf(&q["ext"], "last"), ts]
}

struct Client {
    id: u64,
    tx: SyncSender<Arc<str>>,
    symbols: HashSet<String>,
    sent: HashMap<String, Sig>,
}

static CLIENTS: Mutex<Vec<Client>> = Mutex::new(Vec::new());

pub fn register(symbols: &[String]) -> (u64, Receiver<Arc<str>>) {
    static NEXT: AtomicU64 = AtomicU64::new(1);
    let id = NEXT.fetch_add(1, Ordering::Relaxed);
    let (tx, rx) = sync_channel(2000);
    lock(&CLIENTS).push(Client { id, tx, symbols: symbols.iter().cloned().collect(), sent: HashMap::new() });
    (id, rx)
}

pub fn unregister(id: u64) {
    lock(&CLIENTS).retain(|c| c.id != id);
}

pub fn clients() -> usize {
    lock(&CLIENTS).len()
}

/// Send to everyone; a client whose queue is full is dropped.
pub fn broadcast(v: &Value) {
    let msg: Arc<str> = v.to_string().into();
    lock(&CLIENTS).retain(|c| c.tx.try_send(msg.clone()).is_ok());
}

pub fn tick() {
    TICKS.fetch_add(1, Ordering::Relaxed);
    push_quotes();
    check_alerts();
}

/// Push each client only the quotes that changed since its last message.
pub fn push_quotes() {
    let want: HashSet<String> = lock(&CLIENTS).iter().flat_map(|c| c.symbols.iter().cloned()).collect();
    if want.is_empty() {
        return;
    }
    let quotes: Vec<(String, Value, Sig)> = {
        let mut m = market();
        want.into_iter().filter_map(|s| m.quote(&s).map(|q| (sig(&q), s, q))).map(|(g, s, q)| (s, q, g)).collect()
    };
    lock(&CLIENTS).retain_mut(|c| {
        let mut news = Vec::new();
        for (s, q, g) in &quotes {
            if c.symbols.contains(s) && c.sent.get(s) != Some(g) {
                c.sent.insert(s.clone(), *g);
                news.push(q);
            }
        }
        news.is_empty() || c.tx.try_send(json!({"type": "tick", "quotes": news}).to_string().into()).is_ok()
    });
}

// --- alerts -------------------------------------------------------------------

static ALERTS: Mutex<Vec<Value>> = Mutex::new(Vec::new());

/// The stored list is client-writable: keep only well-formed alerts.
pub fn valid_alert(a: &Value) -> bool {
    let op = gs(a, "op");
    a["symbol"].is_string()
        && a["id"].is_i64()
        && gf(a, "px").is_some()
        && (op == ">" || op == "<" || op == "%" && gf(a, "ref").is_some())
}

pub fn load_alerts() {
    let stored = prefs::get("alerts");
    *lock(&ALERTS) = stored.as_array().into_iter().flatten().filter(|a| valid_alert(a)).cloned().collect();
}

pub fn alerts() -> Vec<Value> {
    lock(&ALERTS).clone()
}

pub fn edit_alerts(f: impl FnOnce(&mut Vec<Value>)) -> Vec<Value> {
    let mut a = lock(&ALERTS);
    f(&mut a);
    let _ = prefs::set("alerts", json!(*a)); // best-effort: alerts still work in memory
    a.clone()
}

pub fn add_alert(sym: &str, op: &str, px: Option<f64>) -> Res<Value> {
    let px = px.filter(|p| p.is_finite() && *p > 0.0 && [">", "<", "%"].contains(&op));
    let (known, last) = {
        let mut m = market();
        (m.uni.contains_key(sym), m.px(sym))
    };
    let Some(px) = px.filter(|_| known) else { return Err("need symbol, op (> < %) and positive finite px".into()) };
    if lock(&ALERTS).len() >= 200 {
        return Err("alert limit reached — remove one first".into());
    }
    let Some(last) = last else { return Err("no live quote for symbol — cannot anchor alert".into()) };
    let mut alert = Value::Null;
    let all = edit_alerts(|a| {
        let taken = a.iter().filter_map(|x| x["id"].as_i64()).max().unwrap_or(0);
        let id = ((now() * 1000.0) as i64).max(taken + 1);
        alert = json!({"id": id, "symbol": sym, "op": op, "px": px, "ref": (op == "%").then_some(last),
                       "created": now() as i64, "triggered": null, "last": last});
        a.push(alert.clone());
    });
    Ok(json!({"ok": true, "alert": alert, "alerts": all}))
}

pub fn alert_hit(a: &Value, px: f64) -> bool {
    let level = gf(a, "px").unwrap_or(f64::NAN);
    match gs(a, "op") {
        ">" => px > level,
        "<" => px < level,
        "%" => gf(a, "ref").is_some_and(|r| r != 0.0 && (px / r - 1.0).abs() * 100.0 >= level),
        _ => false,
    }
}

fn check_alerts() {
    let mut fired = Vec::new();
    {
        // same lock order everywhere: never hold the alerts while taking the market
        let syms: HashSet<String> =
            lock(&ALERTS).iter().filter(|a| a["triggered"].is_null()).map(|a| gs(a, "symbol").into()).collect();
        if syms.is_empty() {
            return;
        }
        let px: HashMap<String, f64> = {
            let mut m = market();
            syms.into_iter().filter_map(|s| m.px(&s).map(|p| (s, p))).collect()
        };
        for a in lock(&ALERTS).iter_mut().filter(|a| a["triggered"].is_null()) {
            let Some(&p) = px.get(gs(a, "symbol")) else { continue };
            a["last"] = json!(p);
            if alert_hit(a, p) {
                a["triggered"] = json!(now() as i64);
                fired.push(a.clone());
            }
        }
    }
    if !fired.is_empty() {
        FIRED.fetch_add(fired.len(), Ordering::Relaxed);
        edit_alerts(|_| {});
        for a in fired {
            broadcast(&json!({"type": "alert", "alert": a}));
        }
    }
}

//! Simulated economic calendar, generated per calendar day from the date so it
//! is stable across restarts. Switched off in live-only mode.

use crate::util::*;
use chrono::Datelike;
use indexmap::IndexMap;
use std::sync::{LazyLock, Mutex};

type Template = (&'static str, &'static str, &'static str, &'static str);
const TEMPLATES: [Template; 12] = [
    ("08:30", "Nonfarm Payrolls", "HIGH", "n"),
    ("08:30", "CPI y/y", "HIGH", "cpi"),
    ("08:30", "Initial Jobless Claims", "MED", "claims"),
    ("08:30", "Retail Sales m/m", "MED", "retail"),
    ("08:30", "PPI y/y", "LOW", "ppi"),
    ("09:45", "S&P Global US PMI", "LOW", "pmi"),
    ("10:00", "ISM Manufacturing Index", "HIGH", "ism"),
    ("10:00", "U. of Michigan Sentiment", "MED", "umich"),
    ("10:00", "Existing Home Sales", "LOW", "homes"),
    ("14:00", "FOMC Rate Decision (upper bound)", "HIGH", "fed"),
    ("14:00", "Treasury Budget", "LOW", "budget"),
    ("16:00", "Consumer Credit", "LOW", "credit"),
];

/// kind -> (low, high, decimals, unit)
fn range(kind: &str) -> (f64, f64, usize, &'static str) {
    match kind {
        "n" => (90.0, 240.0, 0, "k"),
        "cpi" => (2.1, 3.6, 1, "%"),
        "claims" => (205.0, 265.0, 0, "k"),
        "retail" => (0.05, 0.9, 1, "%"),
        "ppi" => (1.8, 3.4, 1, "%"),
        "pmi" => (48.0, 54.5, 1, ""),
        "ism" => (47.5, 54.0, 1, ""),
        "umich" => (58.0, 74.0, 1, ""),
        "homes" => (3.8, 5.2, 2, "m"),
        "fed" => (3.25, 4.25, 2, "%"),
        "budget" => (120.0, 280.0, 0, "b"),
        _ => (8.0, 22.0, 1, "b"),
    }
}

struct Event {
    epoch: i64,
    print: f64,
    body: Value,
}

#[derive(Default)]
struct Calendar {
    day: Option<chrono::NaiveDate>,
    events: IndexMap<String, Event>,
}

static CAL: LazyLock<Mutex<Calendar>> = LazyLock::new(Default::default);

impl Calendar {
    /// Yesterday through four days out, rebuilt once a day.
    fn ensure(&mut self) {
        let t0 = today();
        if self.day == Some(t0) {
            return;
        }
        for off in -1..5 {
            let d = add_days(t0, off);
            let mut rng = PyRandom::new((d.num_days_from_ce() * 7 + 11) as u64);
            let k = rng.randint(3, 5) as usize;
            let mut picks = rng.sample(&TEMPLATES, k);
            picks.sort();
            for (hm, name, imp, kind) in picks {
                let (lo, hi, dec, unit) = range(kind);
                let truth = rng.uniform(lo, hi);
                let mut draw = |spread: f64| rd((truth * (1.0 + rng.gauss(0.0, spread))).max(0.0), dec);
                let (survey, previous, print) = (draw(0.03), draw(0.04), draw(0.05));
                let epoch = et_epoch(d, hm[..2].parse().unwrap_or(0), hm[3..].parse().unwrap_or(0));
                let id = format!("{d}|{name}");
                let actual = if d < t0 || now() > epoch as f64 { Some(print) } else { None };
                let body = json!({"id": id, "day": d.to_string(), "time": hm, "name": name, "imp": imp, "unit": unit,
                                  "survey": survey, "previous": previous, "epoch": epoch, "actual": actual});
                self.events.insert(id, Event { epoch, print, body });
            }
        }
        let first = add_days(t0, -1).to_string();
        self.events.retain(|_, e| gs(&e.body, "day") >= first.as_str());
        self.day = Some(t0);
    }
}

pub fn schedule() -> Vec<Value> {
    let mut c = lock(&CAL);
    c.ensure();
    let mut out: Vec<&Event> = c.events.values().collect();
    out.sort_by_key(|e| e.epoch);
    out.into_iter()
        .map(|e| {
            let done = !e.body["actual"].is_null() || (e.epoch as f64) < now() - 90.0;
            let mut b = e.body.clone();
            b["status"] = json!(if done { "released" } else { "upcoming" });
            b
        })
        .collect()
}

/// Fill in releases whose time just passed and return them.
pub fn update() -> Vec<Value> {
    let mut c = lock(&CAL);
    c.ensure();
    let t = now();
    let due = |e: &&mut Event| e.body["actual"].is_null() && e.epoch as f64 <= t;
    c.events
        .values_mut()
        .filter(due)
        .map(|e| {
            e.body["actual"] = json!(e.print);
            e.body["released_epoch"] = json!(t as i64);
            e.body.clone()
        })
        .collect()
}

pub fn count() -> usize {
    lock(&CAL).events.len()
}

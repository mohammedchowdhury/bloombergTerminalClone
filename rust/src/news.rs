//! Simulated newswire for auto/sim modes. Live-only mode uses real RSS.

use crate::market::{market, Instrument, Market};
use crate::util::*;
use std::collections::VecDeque;
use std::sync::{LazyLock, Mutex};

static TPL: LazyLock<Value> =
    LazyLock::new(|| serde_json::from_str(include_str!("../data/news.json")).expect("embedded templates"));

#[derive(Default)]
struct Wire {
    items: VecDeque<Value>, // oldest first
    next_id: u64,
}

static WIRE: LazyLock<Mutex<Wire>> = LazyLock::new(Default::default);

fn pick(rng: &mut PyRandom, list: &str) -> &'static str {
    rng.choice(rows(&TPL, list)).as_str().unwrap_or("")
}

fn fill(tpl: &str, rng: &mut PyRandom, ins: &Instrument) -> String {
    let pct = ins.px / ins.prev_close.max(1e-9) - 1.0;
    let up = pct >= 0.0;
    let ud = |a: &'static str, b: &'static str| if up { a } else { b };
    let d = ins.dec.min(2);
    let kind_sector = if ins.kind == "eq" { ins.sector.clone() } else { "market".into() };
    // evaluated top to bottom: the draw order is part of the seeded output
    let vals: Vec<(&str, String)> = vec![
        ("NAME", ins.name.clone()),
        ("SYM", ins.symbol.clone()),
        ("px", commas(ins.px, d)),
        ("px2", commas(ins.px * rng.uniform(1.05, 1.3), 0)),
        ("pct", format!("{:.1}", pct.abs() * 100.0 + rng.uniform(0.1, 1.6))),
        ("dir", pick(rng, ud("_UP", "_DN")).into()),
        ("dirs", pick(rng, ud("_UP_S", "_DN_S")).into()),
        ("dirword", ud("higher", "lower").into()),
        ("dirword2", ud("up", "down").into()),
        ("dirpct", format!("{:.1}", pct.abs() * 100.0)),
        ("dir2", ud("firmer", "softer").into()),
        ("hl", if rng.random() < 0.5 { "high" } else { "low" }.into()),
        ("hlpx", commas(if up { ins.high } else { ins.low }, d)),
        ("catalyst", pick(rng, ud("_UP_CATALYSTS", "_DN_CATALYSTS")).into()),
        ("who", pick(rng, "_WHOS").into()),
        ("data", pick(rng, "_DATA").into()),
        ("year", "2027".into()),
        ("bank", pick(rng, "_BANKS").into()),
        ("bb", format!("{:.0}", rng.uniform(5.0, 60.0))),
        ("bbk", pick(rng, "_BBK").into()),
        ("rev", format!("${:.1}B vs est ${:.1}B", rng.uniform(18.0, 96.0), rng.uniform(16.0, 92.0))),
        ("eps", format!("${:.2} vs est ${:.2}", rng.uniform(0.4, 3.4), rng.uniform(0.35, 3.2))),
        ("n", rng.randint(85, 240).to_string()),
        ("ur", format!("{:.1}", rng.uniform(3.9, 4.6))),
        ("cpi", format!("{:.1}", rng.uniform(2.2, 3.4))),
        ("cpi2", format!("{:.1}", rng.uniform(2.4, 3.5))),
        ("level", format!("{},000", rng.choice(&[95, 100, 110, 115, 120, 125]))),
        ("volpct", rng.randint(60, 240).to_string()),
        ("sup", commas(ins.low, d)),
        ("res", commas(ins.high, d)),
        ("si", format!("{:.1}", rng.uniform(1.0, 7.0))),
        ("calls", format!("{}k", rng.randint(2, 40))),
        ("puts", format!("{}k", rng.randint(2, 40))),
        ("iv", format!("{:.0}", rng.uniform(18.0, 65.0))),
        ("imp", format!("{:.1}", rng.uniform(2.0, 9.0))),
        ("strat", pick(rng, "_STRATS").into()),
        ("ambi", pick(rng, "_AMBI").into()),
        ("q1", pick(rng, ud("_q_up", "_q_dn")).into()),
        (
            "q2",
            (*rng.choice(&[
                "Stay nimble into the close.",
                "We like the risk/reward from here.",
                "Watch the front end for confirmation.",
                "Breadth will decide the next leg.",
                "Flows, not fundamentals, are driving this.",
            ]))
            .into(),
        ),
        ("session", pick(rng, "_session_words").into()),
        ("bidside", (*rng.choice(&["heavy", "buy-side", "patient", "strong", "scale-up"])).into()),
        ("bp", format!("{:.0}", rng.uniform(2.0, 14.0))),
        ("exch", ins.exch.clone()),
        ("sector", kind_sector),
    ];
    vals.iter().fold(tpl.to_string(), |s, (k, v)| s.replace(&format!("{{{k}}}"), v))
}

fn category(kind: &str) -> &'static str {
    match kind {
        "eq" => "EQ",
        "fx" => "FX",
        "cmd" => "CMDTY",
        "rate" => "RATES",
        "crypto" => "CRYPTO",
        _ => "MKT",
    }
}

pub fn make_item(m: &Market, rng: &mut PyRandom, ts: f64, cat: Option<&'static str>) -> Value {
    let cat = cat.unwrap_or_else(|| {
        rng.choice(&["MKT", "EQ", "EQ", "EQ", "FX", "CMDTY", "RATES", "CRYPTO", "MACRO"])
    });
    let want = if cat == "MACRO" { "EQ" } else { cat };
    let pool: Vec<&Instrument> = m.uni.values().filter(|i| i.kind != "bond" && category(&i.kind) == want).collect();
    let ins = *rng.choice(&pool);
    let (head, body) = if cat == "MACRO" {
        ("_MACRO_HEADS", ["_ARTICLE_MACRO_A", "_ARTICLE_MACRO_B", "_ARTICLE_MACRO_C"])
    } else {
        let h = match ins.kind.as_str() {
            "eq" => "_EQ_HEADS",
            "fx" => "_FX_HEADS",
            "cmd" => "_CMD_HEADS",
            "rate" => "_RATE_HEADS",
            "crypto" => "_CRYPTO_HEADS",
            _ => "_IDX_HEADS",
        };
        (h, ["_ARTICLE_A", "_ARTICLE_B", "_ARTICLE_C"])
    };
    let head = pick(rng, head);
    let paras: Vec<String> = body
        .iter()
        .map(|p| {
            let t = pick(rng, p);
            fill(t, rng, ins)
        })
        .collect();
    let headline = fill(head, rng, ins);
    let source = pick(rng, "_SOURCES");
    let syms = if cat == "MACRO" || ins.kind == "rate" { vec![] } else { vec![ins.symbol.clone()] };
    let mut w = lock(&WIRE);
    w.next_id += 1;
    let item = json!({"id": w.next_id, "ts": ts as i64, "source": source, "category": cat,
                      "headline": headline, "body": paras.join("\n\n"), "symbols": syms});
    w.items.push_back(item.clone());
    if w.items.len() > 400 {
        w.items.pop_front();
    }
    item
}

/// Backlog: about 70 stories over the past six hours.
pub fn seed() {
    let m = market();
    let mut rng = PyRandom::new(2026);
    let end = now();
    let mut t = end - 6.0 * 3600.0;
    while t < end - 90.0 {
        t += rng.uniform(120.0, 420.0);
        make_item(&m, &mut rng, t.min(end - 60.0), None);
    }
}

/// Newest first.
pub fn latest(limit: usize, sym: Option<&str>) -> Vec<Value> {
    let w = lock(&WIRE);
    let tagged = |i: &&Value| sym.is_none_or(|s| rows(i, "symbols").iter().any(|x| x == s));
    w.items.iter().rev().filter(tagged).take(limit).cloned().collect()
}

pub fn count() -> usize {
    lock(&WIRE).items.len()
}

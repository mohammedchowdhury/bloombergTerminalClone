//! Desk analytics: MBS ladder (MTGE) and central-bank meeting odds (WIRP).

use crate::bonds;
use crate::live;
use crate::market::{market, Market};
use crate::util::*;
use chrono::{Datelike, NaiveDate};
use std::sync::{LazyLock, Mutex};

/// When the coupon is above market, refinancing shortens the effective life:
/// gains compress (negative convexity) while losses extend.
fn mbs_price(y: f64, coupon: f64) -> f64 {
    let itm = (coupon - y * 100.0).max(0.0);
    let years = (30.0 * (-itm * 0.8).exp()).max(2.0);
    let sched = bonds::schedule(add_days(today(), (years * 365.25) as i64), today());
    bonds::price(y, coupon, &sched, today()).clean
}

pub fn mbs_ladder() -> Value {
    mbs_from(&mut market())
}

pub fn mbs_from(m: &mut Market) -> Value {
    let curve = "USGG10YR Index";
    let base = match m.px(curve) {
        Some(px) => px,
        None if m.live_only => {
            return json!({"rows": [], "curve": curve, "curve_px": null, "note": "10Y TREASURY QUOTE UNAVAILABLE"})
        }
        None => 4.0,
    };
    let ladder: Vec<Value> = (0..10)
        .map(|i| {
            let c = 2.0 + 0.5 * i as f64;
            let y = base + (4.6 - c).max(0.0) * 0.18;
            let (p, up, dn) =
                (mbs_price(y / 100.0, c), mbs_price((y + 0.25) / 100.0, c), mbs_price((y - 0.25) / 100.0, c));
            let dy = 0.0025;
            json!({"coupon": rd(c, 3), "px": rd(p, 3), "yld": rd(y, 3),
                   "mod_dur": rd(-(up - dn) / (2.0 * p * dy), 2),
                   "convexity": rd((up + dn - 2.0 * p) / (p * dy * dy), 1),
                   "cpr": rd((4.0 + 52.0 * (c - y).max(0.0) / 3.0).clamp(0.0, 60.0), 1)})
        })
        .collect();
    json!({"rows": ladder, "curve": curve, "curve_px": base,
           "note": "EDUCATIONAL MODEL — prepay-driven effective maturity; deep-ITM coupons are model territory"})
}

/// Decision days from the Fed's published calendar. The 2027 page also lists
/// October 26-27 as a "Monetary Policy Strategy Meeting": not a rate decision.
static FOMC: LazyLock<Mutex<(f64, Vec<NaiveDate>)>> = LazyLock::new(|| {
    let days = ["2027-01-27", "2027-03-17", "2027-04-28", "2027-06-09", "2027-07-28", "2027-09-15", "2027-11-17", "2028-01-26"];
    Mutex::new((0.0, days.iter().filter_map(|d| iso(d)).collect()))
});

/// Pick up newly published dates once a day (background only).
pub fn refresh_fomc() {
    if now() < lock(&FOMC).0 {
        return;
    }
    lock(&FOMC).0 = now() + 3600.0;
    let mut got = live::fetch_fomc().unwrap_or_default();
    got.retain(|d| *d >= today());
    if let Some(&last) = got.last() {
        let mut f = lock(&FOMC);
        let later: Vec<NaiveDate> = f.1.iter().copied().filter(|d| *d > last).collect();
        got.extend(later);
        *f = (now() + 86400.0, got);
    }
}

/// Upcoming scheduled decisions: published dates only, never extrapolated.
fn fed_meetings() -> Vec<NaiveDate> {
    lock(&FOMC).1.iter().copied().filter(|d| *d >= today()).take(12).collect()
}

pub fn wirp() -> Value {
    wirp_from(&mut market())
}

pub fn wirp_from(m: &mut Market) -> Value {
    let live_only = m.live_only;
    let (sofr, u3, u2) = (m.px("SOFR Index"), m.px("USGG3M Index"), m.px("USGG2YR Index"));
    let t0 = today();
    if live_only && (sofr.is_none() || u3.is_none()) {
        let dates: Vec<Value> = fed_meetings()
            .iter()
            .map(|d| {
                json!({"date": d.to_string(), "days": (*d - t0).num_days(), "bank": "FED", "implied": null,
                       "p_hold": null, "p_cut25": null, "p_hike": null, "cum_cuts": null})
            })
            .collect();
        return json!({"current": sofr, "u3": u3, "u2": u2, "live_only": true, "meetings": dates,
                      "note": "odds unavailable — waiting for the SOFR fixing and the 3M bill"});
    }
    let sofr = sofr.unwrap_or(4.30);
    let u3 = u3.unwrap_or(sofr);
    let mut out: Vec<(i64, Value)> = Vec::new();
    let (mut prev_cut, mut prev_hike) = (0.0, 0.0);
    for d in fed_meetings() {
        let days = (d - t0).num_days();
        let implied = sofr + (u3 - sofr) * (days as f64 / 91.0).min(1.0);
        let cut = ((sofr - implied) / 0.25).max(0.0);
        let hike = ((implied - sofr) / 0.25).max(0.0);
        // the marginal move each meeting adds, never the cumulative total again
        let p_cut = (cut - prev_cut as f64).clamp(0.0, 1.0);
        let p_hike = (hike - prev_hike as f64).clamp(0.0, 1.0);
        out.push((
            days,
            json!({"date": d.to_string(), "days": days, "bank": "FED", "implied": rd(implied, 3),
                   "p_hold": rd((1.0 - p_cut - p_hike).max(0.0), 2), "p_cut25": rd(p_cut, 2),
                   "p_hike": rd(p_hike, 2), "cum_cuts": rd(cut, 2)}),
        ));
        (prev_cut, prev_hike) = (cut, hike);
    }
    if !live_only {
        // simulated ECB / BOJ rows, seeded per day
        let mut rng = PyRandom::new(t0.num_days_from_ce() as u64);
        for (bank, rate, days) in [("ECB", 2.15, [21, 49]), ("BOJ", 0.75, [35, 70])] {
            for (i, n) in days.into_iter().enumerate() {
                let cut = *rng.choice(&[0.0, 0.0, 0.25]);
                let p = if cut > 0.0 { 0.6 } else { 0.12 };
                out.push((
                    n,
                    json!({"date": add_days(t0, n).to_string(), "days": n, "bank": bank, "implied": rd(rate - cut, 3),
                           "p_hold": rd(1.0 - p, 2), "p_cut25": p, "p_hike": 0.0, "cum_cuts": rd(cut * (i + 1) as f64, 2)}),
                ));
            }
        }
    }
    out.sort_by_key(|r| r.0);
    let tail = if live_only { "; FED only in live-only mode" } else { "; ECB/BOJ simulated" };
    json!({"current": rd(sofr, 3), "u3": rd(u3, 3), "u2": u2.map(|x| rd(x, 3)), "live_only": live_only,
           "note": format!("FED odds derived from SOFR vs 3M bill{tail}"),
           "meetings": out.into_iter().map(|r| r.1).collect::<Vec<_>>()})
}

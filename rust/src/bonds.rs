//! US Treasuries. Price, yield, coupon and maturity are the live quotes; the
//! risk figures (duration, DV01, convexity) are standard maths on those.

use crate::live::Quote;
use crate::market::{market, Market};
use crate::util::*;
use chrono::{Datelike, Days, Months, NaiveDate};

/// The benchmark issue behind a tenor, as the feed last described it.
#[derive(Default)]
pub struct Terms {
    pub years: u32,
    pub coupon: f64,
    pub maturity: NaiveDate,
    pub yld: f64,
    pub yld_prev: f64,
}

/// What the quote feed says about a bond, beyond its yield.
#[derive(Clone, Debug)]
pub struct BondQuote {
    pub coupon: f64,
    pub maturity: NaiveDate,
    pub px: f64,
    pub prev: Option<f64>,
}

/// Coupons of a bond maturing at month end fall on month ends.
fn minus_six_months(d: NaiveDate) -> NaiveDate {
    let month_end = |d: NaiveDate| d.checked_add_days(Days::new(1)).is_some_and(|n| n.day() == 1);
    let mut p = d.checked_sub_months(Months::new(6)).unwrap_or(d);
    while month_end(d) && !month_end(p) {
        p = add_days(p, 1);
    }
    p
}

/// Remaining semiannual coupon dates; the last one is the maturity.
pub fn schedule(maturity: NaiveDate, today: NaiveDate) -> Vec<NaiveDate> {
    let mut out = Vec::new();
    let mut d = maturity;
    while d > today {
        out.push(d);
        d = minus_six_months(d);
    }
    out.reverse();
    out
}

#[derive(Clone, Copy)]
pub struct Priced {
    pub clean: f64,
    pub accrued: f64,
    pub mac: f64,
    pub conv: f64,
}

/// Price per 100 face. `y` is a decimal yield.
pub fn price(y: f64, coupon: f64, sched: &[NaiveDate], today: NaiveDate) -> Priced {
    let Some(&next) = sched.first() else {
        return Priced { clean: 100.0, accrued: 0.0, mac: 0.0, conv: 0.0 };
    };
    let prev = minus_six_months(next);
    let f = ((today - prev).num_days() as f64 / ((next - prev).num_days().max(1)) as f64).clamp(0.0, 1.0);
    let accrued = coupon / 2.0 * f;
    let disc = 1.0 + y / 2.0;
    let (mut dirty, mut w, mut c) = (0.0, 0.0, 0.0);
    for (t, cf) in flows(coupon, sched, today) {
        let pv = cf / disc.powf(2.0 * t);
        dirty += pv;
        w += t * pv;
        c += t * (t + 0.5) * pv;
    }
    let per = |x: f64| if dirty != 0.0 { x / dirty } else { 0.0 };
    Priced { clean: dirty - accrued, accrued, mac: per(w), conv: per(c) / (disc * disc) }
}

/// (years from today, cash) for each remaining payment.
fn flows(coupon: f64, sched: &[NaiveDate], today: NaiveDate) -> Vec<(f64, f64)> {
    let last = sched.len().wrapping_sub(1);
    let pay = |(i, d): (usize, &NaiveDate)| {
        let t = (*d - today).num_days().max(0) as f64 / 365.25;
        (t, coupon / 2.0 + if i == last { 100.0 } else { 0.0 })
    };
    sched.iter().enumerate().map(pay).collect()
}

impl Market {
    /// Push one real Treasury quote: `q.last` is the yield, the price is its own.
    pub fn apply_bond(&mut self, sym: &str, q: &Quote) {
        let (Some(b), Some(t)) = (&q.bond, self.bonds.get_mut(sym)) else { return };
        (t.coupon, t.maturity, t.yld, t.yld_prev) = (b.coupon, b.maturity, q.last, q.prev.unwrap_or(q.last));
        let ins = &mut self.uni[sym];
        (ins.px, ins.prev_close, ins.source, ins.ts) = (b.px, b.prev.unwrap_or(b.px), "live", now());
    }

    pub fn bond_quote(&self, sym: &str) -> Option<Value> {
        let (i, b) = (self.uni.get(sym).filter(|i| i.is_real())?, self.bonds.get(sym)?);
        let (sched, p) = analytics(b);
        let (px, chg) = (i.px, i.px - i.prev_close);
        let mod_dur = p.mac / (1.0 + b.yld / 200.0);
        Some(json!({
            "symbol": sym, "name": format!("{} {}% {}", i.name, b.coupon, b.maturity), "kind": "bond", "sector": i.sector,
            "exch": i.exch, "ccy": i.ccy, "dec": i.dec, "unit": "", "region": "",
            "px": px, "chg": rd(chg, 3), "pct": if i.prev_close != 0.0 { rd(chg / i.prev_close * 100.0, 3) } else { 0.0 },
            "open": null, "high": null, "low": null, "prev_close": i.prev_close, "volume": null, "yhigh": null, "ylow": null,
            "cap": null, "pe": null, "dy": null, "source": i.source, "ts": i.ts as i64,
            "coupon": b.coupon, "maturity": b.maturity.to_string(), "freq": 2, "yld": rd(b.yld, 3),
            "yld_chg_bp": rd((b.yld - b.yld_prev) * 100.0, 1),
            "accrued": rd(p.accrued, 3), "mac_dur": rd(p.mac, 3), "mod_dur": rd(mod_dur, 3),
            "dv01": rd((px + p.accrued) * mod_dur * 0.0001, 4), "convexity": rd(p.conv, 2),
            "next_coupon": sched.first().map(|d| d.to_string()), "n_coupons": sched.len(), "dirty": rd(px + p.accrued, 3),
            "desc": format!("Current {}-year benchmark. Pays {}% semiannually, matures {}.", b.years, b.coupon, b.maturity),
        }))
    }
}

/// Remaining coupons and risk at the quoted yield. A new issue can be quoted
/// before it settles: nothing is paid or accrued up to its issue date.
fn analytics(b: &Terms) -> (Vec<NaiveDate>, Priced) {
    let issued = b.maturity.checked_sub_months(Months::new(12 * b.years)).unwrap_or_default();
    let mut sched = schedule(b.maturity, today());
    sched.retain(|d| *d > issued);
    let p = price(b.yld / 100.0, b.coupon, &sched, today());
    (sched, p)
}

/// YAS payload: the quote plus cash flows and price/yield sensitivity.
pub fn analysis(sym: &str) -> Option<Value> {
    let m = market();
    let mut out = m.bond_quote(sym)?;
    let b = &m.bonds[sym];
    let (sched, _) = analytics(b);
    let cash = flows(b.coupon, &sched, today()).into_iter().zip(&sched).map(|((t, cf), d)| {
        json!({"date": d.to_string(), "cf": rd(cf, 4), "t": rd(t, 2), "pv": rd(cf / (1.0 + b.yld / 200.0).powf(2.0 * t), 4)})
    });
    out["cashflows"] = cash.collect();
    let at = |bp: i32| rd(price((b.yld + bp as f64 / 100.0) / 100.0, b.coupon, &sched, today()).clean, 3);
    out["sensitivity"] = (-200..=200).step_by(25).map(|bp| json!([bp, at(bp)])).collect();
    Some(out)
}

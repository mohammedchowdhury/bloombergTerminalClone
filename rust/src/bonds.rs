//! Fixed income: a small bond universe priced off the live Treasury curve.
//! Every quote re-derives yield (curve leg + spread) and runs semiannual bond
//! math, so bonds move with the curve. Educational pricing.

use crate::market::{market, Market};
use crate::util::*;
use chrono::NaiveDate;

pub struct Meta {
    pub coupon: f64,
    pub maturity: NaiveDate,
    pub curve: String,
    pub spread_bp: f64,
}

impl Meta {
    pub fn from_row(r: &Value) -> Meta {
        Meta {
            coupon: r[13].as_f64().unwrap_or(0.0),
            maturity: r[14].as_str().and_then(iso).unwrap_or_default(),
            curve: r[15].as_str().unwrap_or("").into(),
            spread_bp: r[16].as_f64().unwrap_or(0.0),
        }
    }
}

fn minus_six_months(d: NaiveDate) -> NaiveDate {
    d.checked_sub_months(chrono::Months::new(6)).unwrap_or(d)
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
    pub dirty: f64,
    pub clean: f64,
    pub accrued: f64,
    pub mac: f64,
    pub conv: f64,
}

/// Price per 100 face. `y` is a decimal yield.
pub fn price(y: f64, coupon: f64, sched: &[NaiveDate], today: NaiveDate) -> Priced {
    let Some(&next) = sched.first() else {
        return Priced { dirty: 100.0, clean: 100.0, accrued: 0.0, mac: 0.0, conv: 0.0 };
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
    Priced { dirty, clean: dirty - accrued, accrued, mac: per(w), conv: per(c) / (disc * disc) }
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

struct Calc {
    y: f64,
    p: Priced,
    mod_dur: f64,
    dv01: f64,
    sched: Vec<NaiveDate>,
    source: &'static str,
}

impl Market {
    /// The curve leg is a rate, never a bond, so this cannot recurse. A leg
    /// without a real quote means no price.
    fn compute(&self, sym: &str) -> Option<Calc> {
        let b = &self.bonds[sym];
        let leg = self.uni.get(&b.curve).filter(|i| i.is_real())?;
        let y = leg.px + b.spread_bp / 100.0;
        let sched = schedule(b.maturity, today());
        let p = price(y / 100.0, b.coupon, &sched, today());
        let mod_dur = p.mac / (1.0 + y / 200.0);
        Some(Calc { y, p, mod_dur, dv01: p.dirty * mod_dur * 0.0001, sched, source: leg.source })
    }

    pub fn bond_quote(&mut self, sym: &str, desc: bool) -> Option<Value> {
        let c = self.compute(sym)?;
        let b = &self.bonds[sym];
        // previous close / open / extremes come from the leg's own, so the
        // bond's change is the curve's real change; price moves against yield
        let at = |y: f64| rd(price((y + b.spread_bp / 100.0) / 100.0, b.coupon, &c.sched, today()).clean, 2);
        let px = rd(c.p.clean, 2);
        let i = &self.uni[&b.curve];
        let (prev, open, high, low) = (at(i.prev_close), at(i.open), at(i.low).max(px), at(i.high).min(px));
        let y_prev = i.prev_close + b.spread_bp / 100.0;
        let chg = px - prev;
        let ins = &self.uni[sym];
        let mut q = json!({
            "symbol": sym, "name": ins.name, "kind": "bond", "sector": ins.sector, "exch": ins.exch,
            "ccy": "USD", "dec": 2, "unit": "", "region": "",
            "px": px, "chg": rd(chg, 3), "pct": if prev != 0.0 { rd(chg / prev * 100.0, 3) } else { 0.0 },
            "open": open, "high": high, "low": low, "prev_close": prev, "volume": 0, "yhigh": null, "ylow": null,
            "cap": 0, "shares": 0, "pe": null, "dy": null,
            "source": c.source, "ts": now() as i64,
            "coupon": b.coupon, "maturity": b.maturity.to_string(), "freq": 2, "yld": rd(c.y, 3),
            "yld_chg_bp": rd((c.y - y_prev) * 100.0, 1), "spread_bp": b.spread_bp, "curve": b.curve,
            "accrued": rd(c.p.accrued, 3), "mac_dur": rd(c.p.mac, 3), "mod_dur": rd(c.mod_dur, 3),
            "dv01": rd(c.dv01, 4), "convexity": rd(c.p.conv, 2),
            "next_coupon": c.sched.first().map(|d| d.to_string()), "dirty_px": rd(c.p.dirty, 3),
        });
        if desc {
            let sign = if b.spread_bp >= 0.0 { "+" } else { "" };
            q["desc"] = json!(format!(
                "{}. Pays {:?}% semiannually, matures {}. Yield derived from {} {sign}{}bp.",
                ins.name, b.coupon, b.maturity, b.curve, b.spread_bp
            ));
        }
        let ins = &mut self.uni[sym];
        (ins.px, ins.prev_close, ins.open, ins.high, ins.low, ins.source) = (px, prev, open, high, low, c.source);
        Some(q)
    }
}

/// YAS payload: analytics, cash flows and price/yield sensitivity.
pub fn analysis(sym: &str) -> Option<Value> {
    let m = market();
    let b = m.bonds.get(sym)?;
    let c = m.compute(sym)?;
    let cash: Vec<Value> = flows(b.coupon, &c.sched, today())
        .into_iter()
        .zip(&c.sched)
        .map(|((t, cf), d)| {
            json!({"date": d.to_string(), "cf": rd(cf, 4), "t": rd(t, 2),
                   "pv": rd(cf / (1.0 + c.y / 200.0).powf(2.0 * t), 4)})
        })
        .collect();
    let sens: Vec<Value> = (-200..=200)
        .step_by(25)
        .map(|bp| json!([bp, rd(price((c.y + bp as f64 / 100.0) / 100.0, b.coupon, &c.sched, today()).clean, 3)]))
        .collect();
    Some(json!({
        "symbol": sym, "name": m.uni[sym].name, "coupon": b.coupon, "maturity": b.maturity.to_string(),
        "freq": 2, "spread_bp": b.spread_bp, "curve": b.curve, "yld": rd(c.y, 3), "clean": rd(c.p.clean, 3),
        "dirty": rd(c.p.dirty, 3), "accrued": rd(c.p.accrued, 3), "mac_dur": rd(c.p.mac, 3),
        "mod_dur": rd(c.mod_dur, 3), "dv01": rd(c.dv01, 4), "convexity": rd(c.p.conv, 2),
        "next_coupon": c.sched.first().map(|d| d.to_string()), "n_coupons": c.sched.len(),
        "cashflows": cash, "sensitivity": sens, "source": c.source,
    }))
}

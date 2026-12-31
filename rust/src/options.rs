//! Model option chain: Black-Scholes with greeks and a heuristic smile. There
//! is no free options feed, so the panel labels these as model prices.

use crate::util::*;
use std::f64::consts::{PI, SQRT_2};

/// Complementary error function (W. J. Cody-style rational fit via the
/// incomplete-gamma continued fraction / series), accurate to ~1e-15.
fn erfc(x: f64) -> f64 {
    let z = x.abs();
    let r = if z < 2.5 {
        // erf series: 2/sqrt(pi) * exp(-z^2) * sum 2^n z^(2n+1) / (2n+1)!!
        let (mut term, mut sum, mut n) = (z, z, 0.0);
        while term > sum * 1e-17 {
            n += 1.0;
            term *= 2.0 * z * z / (2.0 * n + 1.0);
            sum += term;
        }
        1.0 - 2.0 / PI.sqrt() * (-z * z).exp() * sum
    } else {
        let mut f = 0.0;
        for k in (1..=60).rev() {
            f = k as f64 / 2.0 / (z + f);
        }
        (-z * z).exp() / PI.sqrt() / (z + f)
    };
    if x < 0.0 { 2.0 - r } else { r }
}

fn cdf(x: f64) -> f64 {
    0.5 * erfc(-x / SQRT_2)
}

fn pdf(x: f64) -> f64 {
    (-0.5 * x * x).exp() / (2.0 * PI).sqrt()
}

/// [price, delta, gamma, vega, theta]
pub fn bs(s: f64, k: f64, t: f64, r: f64, sigma: f64, call: bool) -> [f64; 5] {
    let sq = sigma * t.sqrt();
    let d1 = ((s / k).ln() + (r + 0.5 * sigma * sigma) * t) / sq;
    let d2 = d1 - sq;
    let kd = k * (-r * t).exp();
    let decay = -s * pdf(d1) * sigma / (2.0 * t.sqrt());
    let (px, delta, theta) = if call {
        (s * cdf(d1) - kd * cdf(d2), cdf(d1), decay - r * kd * cdf(d2))
    } else {
        (kd * cdf(-d2) - s * cdf(-d1), cdf(d1) - 1.0, decay + r * kd * cdf(-d2))
    };
    [px, delta, pdf(d1) / (s * sq), s * pdf(d1) * t.sqrt() / 100.0, theta / 365.0]
}

fn strike_step(px: f64) -> f64 {
    let steps = [(10.0, 0.5), (30.0, 1.0), (80.0, 2.5), (200.0, 5.0), (500.0, 10.0), (2000.0, 25.0), (5000.0, 50.0)];
    steps.iter().find(|(hi, _)| px < *hi).map_or(100.0, |(_, s)| *s)
}

/// 7/14/30/60/90-day expiries, 11 strikes, anchored to realized vol if known.
pub fn chain(sym: &str, vol: f64, spot: f64, vol_mult: f64, realized: Option<f64>) -> Value {
    let r = 0.042;
    let mult = vol_mult.max(0.2);
    let realized = realized.filter(|v| *v != 0.0);
    let base = realized.map_or(vol * 1.15, |v| v * 1.10) * mult;
    let basis = if realized.is_some() { "REALIZED 3M" } else { "MODEL" };
    let step = strike_step(spot);
    let mut atm = (spot / step).round_ties_even() * step;
    let lo = atm - 5.0 * step;
    if lo <= 0.0 {
        atm += step - lo; // keep the whole ladder positive
    }
    let leg = |k: f64, t: f64, iv: f64, call: bool| {
        let [px, d, g, v, th] = bs(spot, k, t, r, iv, call);
        json!({"px": rd(px, 2), "iv": rd(iv * 100.0, 1), "delta": rd(d, 3), "gamma": rd(g, 5),
               "vega": rd(v, 3), "theta": rd(th, 3)})
    };
    let expiries: Vec<Value> = [7, 14, 30, 60, 90]
        .iter()
        .map(|&days| {
            let t = days as f64 / 365.0;
            let ladder: Vec<Value> = (0..11)
                .map(|i| {
                    let k = rd(atm + (i as f64 - 5.0) * step, 4);
                    let m = k / spot - 1.0;
                    let term = 1.0 + 1.6 * (-(days as f64) / 45.0).exp() * (m * m) / 0.04;
                    let iv = (base * term * (1.0 - 0.55 * m)).max(0.05);
                    json!({"strike": k, "call": leg(k, t, iv, true), "put": leg(k, t, iv + 0.012 * m, false)})
                })
                .collect();
            json!({"days": days, "rows": ladder})
        })
        .collect();
    json!({"symbol": sym, "spot": spot, "rate": r, "base_vol": rd(base * 100.0, 1), "vol_mult": rd(vol_mult, 2),
           "vol_basis": format!("{basis}{}", if mult > 1.05 { " · BURST" } else { "" }), "expiries": expiries})
}

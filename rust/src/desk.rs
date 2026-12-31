//! The Fed's published meeting schedule.

use crate::live;
use crate::util::*;
use chrono::NaiveDate;
use std::sync::{LazyLock, Mutex};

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
pub fn fomc() -> Value {
    let t0 = today();
    let days: Vec<Value> = lock(&FOMC).1.iter().filter(|d| **d >= t0).take(12)
        .map(|d| json!({"date": d.to_string(), "days": (*d - t0).num_days()})).collect();
    json!({"meetings": days})
}

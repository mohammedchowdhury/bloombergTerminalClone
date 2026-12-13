"""Desk analytics: MBS ladder (MTGE), central-bank meeting odds (WIRP),
and simulated fundamentals (EE/FA). All deterministic or curve-derived —
no state, computed per request.
"""

import math
import random
from datetime import date

import bonds
import market_data as md


# ---------------------------------------------------------------------------
# MTGE: MBS coupon ladder with prepayment-capped upside (negative convexity)
# ---------------------------------------------------------------------------

def _mbs_price(y_dec, coupon, years=30):
    """MBS price via prepayment-driven effective maturity: when the coupon is
    above market yield, homeowners refinance and the effective WAL shortens —
    gains compress (negative convexity) while losses extend. Smooth in y."""
    import datetime as _dt
    itm = max(coupon - y_dec * 100.0, 0.0)
    eff_years = max(years * math.exp(-itm * 0.8), 2.0)
    mat = date.today() + _dt.timedelta(days=int(eff_years * 365.25))
    sched = bonds._coupon_schedule(mat, date.today())
    _, clean, _, _, _ = bonds.price_from_yield(y_dec, coupon, sched, date.today())
    return clean


def mbs_ladder():
    cq = md.quote("USGG10YR Index")
    base = cq["px"] if cq else 4.0
    rows = []
    c = 2.0
    while c <= 6.5 + 1e-9:
        y = base + max(0.0, (4.6 - c)) * 0.18          # lower coupons: worse prepay → wider OAS-ish
        y0 = y / 100.0
        p = _mbs_price(y0, c)
        yu, yd = (y + 0.25) / 100.0, (y - 0.25) / 100.0
        pu, pd = _mbs_price(yu, c), _mbs_price(yd, c)
        dy = 0.0025
        dur = -(pu - pd) / (2 * p * dy)
        conv = (pu + pd - 2 * p) / (p * dy * dy)
        cpr = 4 + 52 * max(0.0, (c - y)) / 3.0          # refi incentive → CPR %
        rows.append({
            "coupon": round(c, 3), "px": round(p, 3), "yld": round(y, 3),
            "mod_dur": round(dur, 2), "convexity": round(conv, 1),
            "cpr": round(min(max(cpr, 0), 60), 1),
        })
        c += 0.5
    return {"rows": rows, "curve": "USGG10YR Index", "curve_px": base,
            "note": "EDUCATIONAL MODEL — prepay-driven effective maturity; deep-ITM coupons are model territory"}


# ---------------------------------------------------------------------------
# WIRP: policy-path probabilities off the front curve
# ---------------------------------------------------------------------------

_FED_ANCHOR = (2026, 10, 28)         # a known announcement date; meetings ~6-weekly


def _fed_meetings(count=12):
    """Roll the FOMC calendar ~6 weeks from a known anchor so the screen
    never goes stale — always at least `count` meetings, mostly future."""
    import datetime as _dt
    out = []
    d = date(*_FED_ANCHOR)
    while len(out) < count + 8:
        out.append(d)
        d = d + _dt.timedelta(days=42)
    return [m for m in out if m >= date.today()][:count]


def wirp(live_only=False):
    today = date.today()
    sofr_q = md.quote("SOFR Index")
    u3_q = md.quote("USGG3M Index")
    u2_q = md.quote("USGG2YR Index")
    sofr = sofr_q["px"] if sofr_q else 4.30
    u3 = u3_q["px"] if u3_q else sofr
    rows = []
    prev_cut = 0.0
    prev_hike = 0.0
    for dt in _fed_meetings():
        days = (dt - today).days
        implied = sofr + (u3 - sofr) * min(days / 91.0, 1.0)
        total_cut = max(0.0, (sofr - implied) / 0.25)     # cumulative 25bp cuts priced
        total_hike = max(0.0, (implied - sofr) / 0.25)    # cumulative 25bp hikes priced
        # per-meeting odds: the MARGINAL increment each meeting adds over what
        # earlier meetings already absorb — never the cumulative total again
        p_cut25 = min(max(total_cut - prev_cut, 0.0), 1.0)
        p_hike = min(max(total_hike - prev_hike, 0.0), 1.0)
        p_hold = max(0.0, 1.0 - p_cut25 - p_hike)
        rows.append({
            "date": dt.isoformat(), "days": days, "bank": "FED",
            "implied": round(implied, 3),
            "p_hold": round(p_hold, 2), "p_cut25": round(p_cut25, 2),
            "p_hike": round(p_hike, 2),
            "cum_cuts": round(total_cut, 2),
        })
        prev_cut, prev_hike = total_cut, total_hike
    if not live_only:
        # cosmetic ECB / BOJ rows seeded per day (invented — hidden in live-only)
        rng = random.Random(today.toordinal())
        for bank, rate, meet_days in (("ECB", 2.15, [21, 49]), ("BOJ", 0.75, [35, 70])):
            for i, days in enumerate(meet_days):
                cut = rng.choice([0, 0, 0.25])
                rows.append({
                    "date": (today + __import__("datetime").timedelta(days=days)).isoformat(),
                    "days": days, "bank": bank, "implied": round(rate - cut, 3),
                    "p_hold": round(1.0 - (0.6 if cut else 0.12), 2),
                    "p_cut25": round(0.6 if cut else 0.12, 2), "p_hike": 0.0,
                    "cum_cuts": round(cut * (i + 1), 2),
                })
    rows.sort(key=lambda r: r["days"])
    return {"current": round(sofr, 3), "u3": round(u3, 3),
            "u2": round(u2_q["px"], 3) if u2_q else None,
            "live_only": live_only,
            "note": "FED odds derived from SOFR vs 3M bill" + ("; FED only in live-only mode" if live_only else "; ECB/BOJ simulated"),
            "meetings": rows}

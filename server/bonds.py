"""Fixed income: a small bond universe priced off the live Treasury curve.

Bonds are DERIVED instruments — they have no state of their own. Every quote
re-derives yield (curve leg + credit spread) and runs standard semiannual
bond math (price, accrued, durations, DV01, convexity). When the curve legs
tick every second, bond prices tick with them, inverted.

Educational pricing: 30/360-style integer-period discounting, actual-day
accrued. Not investment advice.
"""

import calendar
import time
from datetime import date

import market_data as md

BONDS = {}            # symbol -> meta
_last = {}            # symbol -> last quote (for chg stability within a second)


def _month_minus6(d):
    m = d.month - 6
    y = d.year
    if m <= 0:
        m += 12
        y -= 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _coupon_schedule(maturity, today):
    """Remaining coupon dates (semiannual), first = next coupon, last = maturity."""
    out = []
    d = maturity
    while d > today:
        out.append(d)
        d = _month_minus6(d)
    out.reverse()
    return out


def price_from_yield(y, coupon, sched_dates, today):
    """(dirty, clean, accrued, mac_dur_yrs, convexity) per 100 face. y in decimal.

    Cashflows are discounted by actual year-fraction to each coupon date
    (30/360-style semiannual compounding, real dates for the stub)."""
    n = len(sched_dates)
    if n <= 0:
        return 100.0, 100.0, 0.0, 0.0, 0.0
    nxt = sched_dates[0]
    prv = _month_minus6(nxt)
    f = max(0.0, min(1.0, (today - prv).days / max((nxt - prv).days, 1)))
    accrued = coupon / 2 * f
    disc = 1.0 + y / 2
    dirty = 0.0
    wsum = 0.0
    csum = 0.0
    for d in sched_dates:
        t = max((d - today).days, 0) / 365.25
        p = 2.0 * t                                  # period count for compounding
        cf = coupon / 2 + (100.0 if d == sched_dates[-1] else 0.0)
        pv = cf / disc ** p
        dirty += pv
        wsum += t * pv
        csum += t * (t + 0.5) * pv
    mac = wsum / dirty if dirty else 0.0
    conv = csum / dirty / (disc * disc) if dirty else 0.0
    return dirty, dirty - accrued, accrued, mac, conv


def yield_from_price(clean, coupon, sched_dates, today):
    """Bisection solver: yield (decimal) for a clean price."""
    lo, hi = 0.0001, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        _, c, _, _, _ = price_from_yield(mid, coupon, sched_dates, today)
        if c > clean:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


# --- universe ---------------------------------------------------------------
# (symbol, name, sector, exch, coupon %, maturity, curve leg, spread bp, desc)

def B(sym, name, sector, exch, coupon, mat, curve, spread_bp, desc=""):
    ins = md._add(sym, name, "bond", sector, exch, "USD", 100.0, 0.06, 2)
    ins.shares = 0
    ins.eps = 0
    BONDS[sym] = {"coupon": coupon, "maturity": mat, "curve": curve,
                  "spread_bp": spread_bp, "sched": _coupon_schedule(mat, date.today()),
                  "desc": desc or name}
    return ins


# US Treasuries — priced flat off their curve tenor (spread 0)
B("T 4.125 08/27 Govt", "US Treasury Note 4.125% 08/31/27", "Government", "UST",
  4.125, date(2027, 8, 31), "USGG2YR Index", 0)
B("T 3.875 06/29 Govt", "US Treasury Note 3.875% 06/30/29", "Government", "UST",
  3.875, date(2029, 6, 30), "USGG5YR Index", 0)
B("T 4.0 08/34 Govt", "US Treasury Note 4.0% 08/15/34", "Government", "UST",
  4.0, date(2034, 8, 15), "USGG10YR Index", 0)
B("T 4.625 02/45 Govt", "US Treasury Bond 4.625% 02/15/45", "Government", "UST",
  4.625, date(2045, 2, 15), "USGG30YR Index", 0)

# Investment-grade corporates — spread over the 10Y
B("AAPL 3.35 02/50 Corp", "Apple Inc 3.35% 02/23/50", "Corporate", "TRACE",
  3.35, date(2050, 2, 23), "USGG10YR Index", 55)
B("MSFT 3.3 08/50 Corp", "Microsoft Corp 3.3% 08/03/50", "Corporate", "TRACE",
  3.3, date(2050, 8, 3), "USGG10YR Index", 62)
B("JPM 4.6 04/33 Corp", "JPMorgan Chase 4.6% 04/01/33", "Corporate", "TRACE",
  4.6, date(2033, 4, 1), "USGG10YR Index", 78)
B("GS 4.75 04/34 Corp", "Goldman Sachs 4.75% 04/18/34", "Corporate", "TRACE",
  4.75, date(2034, 4, 18), "USGG10YR Index", 85)

# Munis — typically yield below Treasuries at the long end
B("CA ST 5.0 07/45 Muni", "California ST 5.0% 07/01/45", "Municipal", "MUNI",
  5.0, date(2045, 7, 1), "USGG10YR Index", -45)
B("NYC 5.25 06/41 Muni", "New York City GO 5.25% 06/15/41", "Municipal", "MUNI",
  5.25, date(2041, 6, 15), "USGG10YR Index", -60)
B("TX 4.7 03/44 Muni", "Texas GO 4.7% 03/15/44", "Municipal", "MUNI",
  4.7, date(2044, 3, 15), "USGG10YR Index", -50)


def compute(sym):
    """Derived analytics for one bond, off the current curve leg quote."""
    meta = BONDS[sym]
    cq = md.quote(meta["curve"])
    y = (cq["px"] if cq else 4.0) + meta["spread_bp"] / 100.0
    today = date.today()
    # the schedule was frozen at import time: once a coupon date passes it
    # would price a paid cashflow and accrue a full period — rebuild it
    if meta["sched"] and meta["sched"][0] <= today:
        meta["sched"] = _coupon_schedule(meta["maturity"], today)
    dirty, clean, accrued, mac, conv = price_from_yield(
        y / 100.0, meta["coupon"], meta["sched"], today)
    disc = 1.0 + y / 200.0
    mod = mac / disc
    return {
        "yld": y, "dirty": dirty, "clean": clean, "accrued": accrued,
        "mac_dur": mac, "mod_dur": mod, "convexity": conv,
        "dv01": dirty * mod * 0.0001,
        "sched": meta["sched"], "n": len(meta["sched"]),
        "source": cq["source"] if cq else "sim",
    }


def bond_quote(sym, with_desc=False):
    """md.quote-compatible dict for a bond. Also writes the derived price back
    into the instrument so history/DES stay consistent."""
    ins = md.UNIVERSE[sym]
    meta = BONDS[sym]
    with md._lock:
        c = compute(sym)
        now = time.time()
        if _last.get(sym) is None:            # first quote of the process
            ins.prev_close = round(c["clean"], ins.dec)
            meta["open_yld"] = c["yld"]
        ins.px = round(c["clean"], ins.dec)
        ins.high = max(ins.high, ins.px)
        ins.low = min(ins.low, ins.px)
        ins.source = c["source"]
        y_open = meta.get("open_yld", c["yld"])
        chg = ins.px - ins.prev_close
        q = {
            "symbol": sym, "name": ins.name, "kind": "bond",
            "sector": ins.sector, "exch": ins.exch, "ccy": "USD", "dec": ins.dec,
            "unit": "", "region": "",
            "px": ins.px, "chg": round(chg, ins.dec + 1),
            "pct": round(chg / ins.prev_close * 100, 3) if ins.prev_close else 0,
            "open": ins.open, "high": ins.high, "low": ins.low,
            "prev_close": ins.prev_close, "volume": 0, "vwap": ins.px,
            "yhigh": (None if md.LIVE_ONLY else round(ins.px * 1.02, ins.dec)),
            "ylow": (None if md.LIVE_ONLY else round(ins.px * 0.98, ins.dec)),
            "bid": round(ins.px - 0.06, ins.dec), "ask": round(ins.px + 0.06, ins.dec),
            "bs": 0, "as_": 0, "cap": 0, "shares": 0, "eps": 0, "pe": None, "dy": None,
            "source": c["source"], "ts": int(now),
            # bond extras
            "coupon": meta["coupon"], "maturity": meta["maturity"].isoformat(),
            "freq": 2, "yld": round(c["yld"], 3),
            "yld_chg_bp": round((c["yld"] - y_open) * 100, 1),
            "spread_bp": meta["spread_bp"], "curve": meta["curve"],
            "accrued": round(c["accrued"], 3),
            "mac_dur": round(c["mac_dur"], 3), "mod_dur": round(c["mod_dur"], 3),
            "dv01": round(c["dv01"], 4), "convexity": round(c["convexity"], 2),
            "next_coupon": c["sched"][0].isoformat() if c["sched"] else None,
            "dirty_px": round(c["dirty"], 3),
        }
        _last[sym] = q
        if with_desc:
            q["desc"] = (f"{ins.name}. Pays {meta['coupon']}% semiannually, matures "
                         f"{meta['maturity'].isoformat()}. Yield derived from {meta['curve']} "
                         f"{'+' if meta['spread_bp'] >= 0 else ''}{meta['spread_bp']}bp.")
        return q


def analysis(sym):
    """Full YAS payload: analytics + cashflow schedule + price/yield sensitivity."""
    meta = BONDS[sym]
    with md._lock:
        c = compute(sym)
        today = date.today()
        flows = []
        for d in meta["sched"]:
            cf = meta["coupon"] / 2 + (100.0 if d == meta["sched"][-1] else 0.0)
            t = max((d - today).days, 0) / 365.25
            flows.append({
                "date": d.isoformat(),
                "cf": round(cf, 4),
                "t": round(t, 2),
                "pv": round(cf / (1 + c["yld"] / 200) ** (2 * t), 4),
            })
        y0 = c["yld"]
        sens = []
        for bp in range(-200, 201, 25):
            _, cl, _, _, _ = price_from_yield((y0 + bp / 100.0) / 100.0,
                                              meta["coupon"], meta["sched"], today)
            sens.append([bp, round(cl, 3)])
        return {"symbol": sym, "name": md.UNIVERSE[sym].name,
                "coupon": meta["coupon"], "maturity": meta["maturity"].isoformat(),
                "freq": 2, "spread_bp": meta["spread_bp"], "curve": meta["curve"],
                "yld": round(c["yld"], 3), "clean": round(c["clean"], 3),
                "dirty": round(c["dirty"], 3), "accrued": round(c["accrued"], 3),
                "mac_dur": round(c["mac_dur"], 3), "mod_dur": round(c["mod_dur"], 3),
                "dv01": round(c["dv01"], 4), "convexity": round(c["convexity"], 2),
                "next_coupon": meta["sched"][0].isoformat() if meta["sched"] else None,
                "n_coupons": c["n"],
                "cashflows": flows, "sensitivity": sens,
                "source": c["source"]}

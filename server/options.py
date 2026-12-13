"""Simulated equity options: Black-Scholes chain with greeks and an IV smile.

Educational pricing only — vol parameters are heuristic, there is no market
feed for options. Standard library only.
"""

import math


def _norm_cdf(x):
    return 0.5 * math.erfc(-x / math.sqrt(2.0))


def _norm_pdf(x):
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def bs(S, K, T, r, sigma, call):
    """(price, delta, gamma, vega, theta) for one option."""
    if T <= 0 or sigma <= 0:
        intrinsic = max(S - K, 0.0) if call else max(K - S, 0.0)
        return intrinsic, (1.0 if call and S > K else 0.0 if call else (-1.0 if S < K else 0.0)), 0.0, 0.0, 0.0
    sq = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (r + 0.5 * sigma * sigma) * T) / sq
    d2 = d1 - sq
    disc = math.exp(-r * T)
    if call:
        px = S * _norm_cdf(d1) - K * disc * _norm_cdf(d2)
        delta = _norm_cdf(d1)
        theta = (-S * _norm_pdf(d1) * sigma / (2 * math.sqrt(T))
                 - r * K * disc * _norm_cdf(d2)) / 365.0
    else:
        px = K * disc * _norm_cdf(-d2) - S * _norm_cdf(-d1)
        delta = _norm_cdf(d1) - 1.0
        theta = (-S * _norm_pdf(d1) * sigma / (2 * math.sqrt(T))
                 + r * K * disc * _norm_cdf(-d2)) / 365.0
    gamma = _norm_pdf(d1) / (S * sq)
    vega = S * _norm_pdf(d1) * math.sqrt(T) / 100.0
    return px, delta, gamma, vega, theta


def _strike_step(px):
    for step, lo_hi in ((0.5, (0, 10)), (1, (10, 30)), (2.5, (30, 80)), (5, (80, 200)),
                        (10, (200, 500)), (25, (500, 2000)), (50, (2000, 5000)), (100, (5000, None))):
        lo, hi = lo_hi
        if px < (hi if hi is not None else float("inf")):
            return step
    return 250


def _iv(S, K, T_days, base_vol):
    """Heuristic smile: steeper for short tenors, slight downside skew."""
    m = (K / S - 1.0)
    term = 1.0 + 1.6 * math.exp(-T_days / 45.0) * (m * m) / 0.04
    skew = 1.0 - 0.55 * m
    return max(base_vol * term * skew, 0.05)


def chain(ins, spot, vol_mult=1.0, realized_vol=None):
    """Full chain for one instrument: 7/14/30/60/90-day expiries, 11 strikes.

    vol_mult scales the whole surface (e.g. a market-wide vol burst after a
    data release widens every strike's IV). When a realized volatility is
    supplied it anchors the surface to the market instead of the static guess."""
    S = float(spot)
    r = 0.042
    mult = max(0.2, float(vol_mult))
    base_vol = (realized_vol * 1.10) if realized_vol else (ins.vol * 1.15)
    base_vol *= mult
    vol_basis = ("REALIZED 3M" if realized_vol else "MODEL") + \
        (" · BURST" if mult > 1.05 else "")
    step = _strike_step(S)
    atm = round(S / step) * step
    # keep the whole 11-strike ladder positive: a sub-$2.50 spot would zero
    # the anchor and silently truncate the grid to a one-sided chain
    lo = atm - 5 * step
    if lo <= 0:
        atm += step - lo
    strikes = [atm + (i - 5) * step for i in range(11)]
    strikes = [round(k, 4) for k in strikes if k > 0]
    if not strikes:
        strikes = [step]
    expiries = []
    for days in (7, 14, 30, 60, 90):
        T = days / 365.0
        rows = []
        for K in strikes:
            ivc = _iv(S, K, days, base_vol)
            ivp = ivc + 0.012 * (K / S - 1.0)      # tiny put-skew separation
            c_px, c_de, c_ga, c_ve, c_th = bs(S, K, T, r, ivc, True)
            p_px, p_de, p_ga, p_ve, p_th = bs(S, K, T, r, ivp, False)
            rows.append({
                "strike": K,
                "call": {"px": round(c_px, 2), "iv": round(ivc * 100, 1), "delta": round(c_de, 3),
                         "gamma": round(c_ga, 5), "vega": round(c_ve, 3), "theta": round(c_th, 3)},
                "put": {"px": round(p_px, 2), "iv": round(ivp * 100, 1), "delta": round(p_de, 3),
                        "gamma": round(p_ga, 5), "vega": round(p_ve, 3), "theta": round(p_th, 3)},
            })
        expiries.append({"days": days, "rows": rows})
    return {"symbol": ins.symbol, "spot": S, "rate": r,
            "base_vol": round(base_vol * 100, 1), "vol_mult": round(vol_mult, 2),
            "vol_basis": vol_basis,
            "expiries": expiries}

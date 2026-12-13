"""Jobs-market dashboard — US labor data, official FRED series (keyless,
fredgraph.csv through the same fetcher/cache as the macro panel).

Headlines: nonfarm payrolls (level + monthly change + 3-month average),
unemployment rate, initial/continuing claims (weekly, with the standard
4-week average), JOLTS openings/hires/quits, participation, the
employment-population ratio, and average hourly earnings (YoY). The Sahm
rule — 3-month average unemployment minus its trailing-12-month low, with
the recession line at +0.50pp — is computed from the published series, not
quoted from a press release.
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import macro as _m

_lock = threading.Lock()
_cache = None                       # (ts, payload)
_CACHE_TTL = 600                    # 10 min: fresher than FRED publishes, kind to FRED

# (FRED id, display name, unit, kind, fetch days) — kind mirrors macro.py:
# "index" also computes YoY; "rate"/"level" print as-is
SERIES = [
    ("PAYEMS", "Nonfarm Payrolls", "k jobs", "level", 900),
    ("UNRATE", "Unemployment Rate", "%", "rate", 900),
    ("ICSA", "Initial Claims (weekly)", "k", "level", 400),
    ("CCSA", "Continuing Claims (weekly)", "k", "level", 400),
    ("JTSJOL", "Job Openings — JOLTS", "k", "level", 900),
    ("JTSHIL", "Hires — JOLTS", "k", "level", 900),
    ("JTSQUR", "Quits Rate — JOLTS", "%", "rate", 900),
    ("CIVPART", "Labor Force Participation", "%", "rate", 900),
    ("EMRATIO", "Employment-Population Ratio", "%", "rate", 900),
    ("CES0500000003", "Avg Hourly Earnings — Private", "$/hr", "index", 900),
]


def _sahm(unrate_vals):
    """Sahm rule from a monthly unemployment series: 3-month average minus the
    trailing-12-month low. ≥0.50pp has preceded every US recession since 1970
    (Sahm 2019). Returns (value, signal)."""
    if not unrate_vals or len(unrate_vals) < 13:
        return None, False
    v = sum(unrate_vals[-3:]) / 3 - min(unrate_vals[-13:])
    return round(v, 2), v >= 0.50


def _wma4(vals):
    return round(sum(vals[-4:]) / 4, 1) if len(vals) >= 4 else None


def _merge_stale(rows, prev_rows):
    """Carry last-good values forward when a fresh fetch fails — a FRED hiccup
    must never blank numbers that exist. Failed rows are flagged stale.
    Returns True when anything was carried."""
    prev = {r["id"]: r for r in (prev_rows or []) if r.get("last") is not None}
    degraded = False
    for r in rows:
        if r.get("last") is None and r["id"] in prev:
            old = prev[r["id"]]
            for k in ("last", "prev", "chg", "avg3m", "wma4", "yoy",
                      "obs_date", "history"):
                if k in old:
                    r[k] = old[k]
            r["stale"] = True
            degraded = True
    return degraded


def jobs(fresh=False):
    """Labor dashboard. Cache is a 10-minute courtesy, not a staleness feature:
    REFRESH (?fresh=1) re-pulls every series from FRED on the spot, and a
    failed refetch falls back to the last good values (flagged stale) instead
    of wiping them."""
    global _cache
    now = time.time()
    if not fresh:
        with _lock:
            if _cache and now - _cache[0] < _CACHE_TTL:
                return _cache[1]

    def one(s):
        sid, name, unit, kind, days = s
        try:
            got = _m._series(sid, kind, days, 13, fresh=fresh)
        except Exception:
            got = None
        if not got:
            return {"id": sid, "name": name, "unit": unit, "last": None}
        row = {"id": sid, "name": name, "unit": unit, **got}
        if got.get("yoy") is not None:
            row["yoy"] = round(got["yoy"], 2)       # wages only — levels' YoY is noise
        else:
            row.pop("yoy", None)
        hist = got.get("history") or []
        if got.get("last") is not None and got.get("prev") is not None:
            row["chg"] = round(got["last"] - got["prev"], 1)
        if sid == "PAYEMS" and len(hist) >= 4:
            deltas = [hist[i][1] - hist[i - 1][1] for i in range(len(hist) - 3, len(hist))]
            row["avg3m"] = round(sum(deltas) / len(deltas), 1)
        if sid == "ICSA" and len(hist) >= 4:
            row["wma4"] = _wma4([x[1] for x in hist[-4:]])
        return row

    with ThreadPoolExecutor(max_workers=4) as ex:
        rows = list(ex.map(one, SERIES))

    prev_payload = _cache[1] if _cache else None
    degraded = _merge_stale(rows, (prev_payload or {}).get("rows") or [])

    unrate = next((r.get("history") for r in rows if r["id"] == "UNRATE"), None)
    sv, sig = _sahm([x[1] for x in unrate]) if unrate else (None, False)
    payload = {
        "source": "live",
        "fetched": int(now),
        "degraded": degraded,
        "note": "OFFICIAL FRED LABOR SERIES (ST. LOUIS FED) · PAYROLLS CHG = MONTHLY NET · "
                "SAHM = 3M AVG UNEMPLOYMENT MINUS TRAILING-12M LOW, RECESSION LINE +0.50PP",
        "rows": rows,
        "sahm": {"value": sv, "signal": sig},
    }
    with _lock:
        _cache = (now, payload)
    return payload

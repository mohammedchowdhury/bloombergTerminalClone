"""Macro dashboard — official FRED series, keyless, via fredgraph.csv.

Every number on the macro panel comes from the St. Louis Fed's public CSV
endpoint (https://fred.stlouisfed.org/graph/fredgraph.csv?id=SERIES). Index-
level series are shown as level + year-over-year computed from the last 13
observations; rate/spread series print as-is. No forecasts, no invented
release dates — the observation date of each series is the real one.
"""
import csv
import io
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

_UA = {"User-Agent": "Mozilla/5.0 (Macintosh) AppleWebKit/537.36"}
_lock = threading.Lock()
_cache = {}            # sid -> (ts, parsed)

# (id, display name, unit, kind, fetch window days, YoY lookback obs)
# — lookback = observations spanned INCLUDING the latest, so 13 monthly
# observations = a true 12-month change; 5 quarterly = 4 quarters
SERIES = [
    ("CPIAUCSL", "CPI-U (All Items)", "idx", "index", 900, 13),
    ("PCEPILFE", "Core PCE Price Index", "idx", "index", 900, 13),
    ("UNRATE", "Unemployment Rate", "%", "rate", 900, 13),
    ("PAYEMS", "Nonfarm Payrolls", "k jobs", "index", 900, 13),
    ("RSAFS", "Retail Sales", "$M", "index", 900, 13),
    ("GDPC1", "Real GDP", "$B", "index", 2900, 5),
    ("T10Y2Y", "10Y-2Y Treasury Spread", "%", "rate", 400, 13),
    ("FEDFUNDS", "Effective Fed Funds", "%", "rate", 900, 13),
]


def _fetch(sid, days=800):
    """fredgraph.csv via curl (Python's urllib hangs on FRED's CDN), with a
    urllib retry as fallback for systems without curl."""
    import subprocess
    start = (date.today() - timedelta(days=days)).isoformat()
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd={start}"
    text = ""
    try:
        # --fail: an HTML error page must not parse as an empty success
        proc = subprocess.run(["curl", "-s", "--fail", "-m", "30", url],
                              capture_output=True, timeout=45)
        if proc.returncode == 0 and proc.stdout:
            text = proc.stdout.decode(errors="replace")
    except Exception:
        text = ""
    if not text:
        last_err = None
        for wait in (0, 3):
            if wait:
                time.sleep(wait)
            try:
                req = urllib.request.Request(url, headers=_UA)
                with urllib.request.urlopen(req, timeout=25) as r:
                    text = r.read(30_000_000).decode(errors="replace")
                break
            except Exception as e:
                last_err = e
                text = ""
        else:
            raise last_err if last_err else RuntimeError("fred fetch failed")
    out = []
    for row in csv.DictReader(io.StringIO(text)):
        date_s = (row.get("observation_date") or row.get("DATE") or "").strip()
        val_s = (row.get(sid) or row.get("value") or "").strip()
        if not date_s or not val_s:
            continue
        try:
            out.append([date_s, float(val_s)])
        except ValueError:
            continue                              # FRED prints "." for missing
    return out


def _series(sid, kind, days=800, lookback=13, fresh=False):
    """Parsed series {last, prev, yoy, obs_date, history} or None.

    lookback = observation span INCLUDING the latest (13 monthly obs = true
    12-month YoY, 5 quarterly = 4 quarters). A failed fetch is cached only
    for 60s — a FRED hiccup must not blank a series for the full TTL."""
    now = time.time()
    if not fresh:
        with _lock:
            hit = _cache.get(sid)
            if hit and now - hit[0] < hit[2]:
                return hit[1]
    try:
        obs = _fetch(sid, days)
    except Exception:
        obs = []
    out = None
    if obs:
        if kind == "index" and len(obs) > lookback:
            last, yr = obs[-1][1], obs[-lookback][1]
            yoy = (last / yr - 1) * 100 if yr else None
        else:
            yoy = None
        prev = obs[-2][1] if len(obs) >= 2 else None
        out = {"last": obs[-1][1], "prev": prev, "yoy": yoy,
               "obs_date": obs[-1][0], "history": obs[-26:]}
    with _lock:
        _cache[sid] = (now, out, 6 * 3600 if out else 60)
    return out


def macro():
    def one(s):
        sid, name, unit, kind, days, lookback = s
        try:
            got = _series(sid, kind, days, lookback)
        except Exception:
            got = None
        if not got:
            return {"id": sid, "name": name, "unit": unit, "kind": kind, "last": None}
        return {"id": sid, "name": name, "unit": unit, "kind": kind, **got}

    with ThreadPoolExecutor(max_workers=4) as ex:
        rows = list(ex.map(one, SERIES))
    return {"source": "live",
            "note": ("OFFICIAL FRED SERIES (ST. LOUIS FED) — LEVELS & YEAR-OVER-YEAR "
                     "COMPUTED FROM PUBLISHED OBSERVATIONS"),
            "series": rows}

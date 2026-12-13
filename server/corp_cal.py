"""Corporate calendars — earnings and dividends from Nasdaq's public API.

Same host the terminal already trusts for chart history (api.nasdaq.com,
keyless). Earnings rows carry the real consensus EPS estimate and analyst
count; dividend rows carry the declared amount and the official ex/record/
payment dates. Cached 6h — calendars move at most once a day.
"""
import json
import re
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

_UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
       "Accept": "application/json"}
_lock = threading.Lock()
_cache = {}            # (kind, ymd) -> (ts, rows)


def _rows_of(data):
    """Earnings live at data.rows; dividends nest at data.calendar.rows."""
    data = data.get("data") or {}
    if isinstance(data.get("rows"), list):
        return data["rows"]
    cal = data.get("calendar")
    if isinstance(cal, dict) and isinstance(cal.get("rows"), list):
        return cal["rows"]
    if isinstance(cal, list):
        return cal
    return []


def _get_day(kind, d):
    now = time.time()
    key = (kind, d.isoformat())
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < 6 * 3600:
            return hit[1]
    url = f"https://api.nasdaq.com/api/calendar/{kind}?date={d.isoformat()}"
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=12) as r:
        data = json.loads(r.read(30_000_000).decode(errors="replace"))
    rows = _rows_of(data)
    with _lock:
        _cache[key] = (now, rows)
    return rows


def _num(txt):
    """'$3,318,209,790' / '$0.05' / '($0.05)' / 0.5 (numeric) -> float or None."""
    if txt is None or txt == "":
        return None
    if isinstance(txt, (int, float)):
        return float(txt)                  # Nasdaq sends numeric rates here and there
    neg = "(" in txt
    v = re.sub(r"[^0-9.]", "", txt)
    if not v:
        return None
    try:
        x = float(v)
    except ValueError:
        return None
    return -x if neg else x


def _norm_earnings(rows, d):
    out = []
    for r in rows:
        try:
            n_ests = int(r.get("noOfEsts") or 0)
        except (TypeError, ValueError):
            n_ests = 0                     # Nasdaq sends "n/a"-style junk here
        out.append({
            "date": d.isoformat(),
            "symbol": (r.get("symbol") or "").strip().upper(),
            "name": r.get("name") or "",
            "time": r.get("time") or "time-not-supplied",
            "eps_est": _num(r.get("epsForecast")),
            "n_ests": n_ests,
            "mktcap": _num(r.get("marketCap")),
            "fiscal_q": r.get("fiscalQuarterEnding") or "",
        })
    return out


def _norm_dividends(rows, d):
    out = []
    for r in rows:
        try:
            out.append({
                "date": d.isoformat(),
                "symbol": (r.get("symbol") or "").strip().upper(),
                "name": r.get("companyName") or "",
                "amount": _num(r.get("dividend_Rate") or r.get("dividend")),
                "yield_pct": _num(r.get("yield")),
                "ex_date": r.get("dividend_Ex_Date") or r.get("exDividend_Date_") or "",
                "record": r.get("record_Date") or r.get("recordDate") or "",
                "declare": r.get("declarationDate") or "",
                "pay": r.get("payment_Date") or r.get("dividendPaymentDate") or "",
            })
        except Exception:
            continue                       # skip a malformed row, keep the day
    return out


def calendar(kind="earnings", days=7):
    """Next `days` trading days (calendar days requested, empty days skipped)."""
    kind = "earnings" if kind not in ("earnings", "dividends") else kind
    norm = _norm_earnings if kind == "earnings" else _norm_dividends
    dates = [date.today() + timedelta(days=i) for i in range(max(1, min(days, 14)))]

    def one(d):
        try:
            return norm(_get_day(kind, d), d)
        except Exception:
            return []

    with ThreadPoolExecutor(max_workers=4) as ex:
        rows = [r for rs in ex.map(one, dates) for r in rs]
    return {"source": "live", "kind": kind, "days": len(dates),
            "note": ("CONSENSUS EPS ESTIMATES ARE ANALYST COUNT-WEIGHTED, FROM NASDAQ'S "
                     "PUBLIC CALENDAR" if kind == "earnings" else
                     "OFFICIAL DECLARED DIVIDENDS FROM NASDAQ'S PUBLIC CALENDAR"),
            "rows": rows}

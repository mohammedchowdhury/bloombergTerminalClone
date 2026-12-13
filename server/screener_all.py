"""Whole-market equity screener — Nasdaq's official screener download.

One request to api.nasdaq.com/api/screener/stocks?download=true returns
every US-listed common stock (~7,000 rows: symbol, name, last sale, net
change, % change, volume, market cap, country). This is a bulk snapshot
("last price as of <date>"), not a ticking feed — labeled that way on the
panel. Cached 5 minutes; the underlying list refreshes continuously.
"""
import json
import re
import threading
import time
import urllib.request

_UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
       "Accept": "application/json"}
_lock = threading.Lock()
_cache = {}              # market -> (ts, payload)
_URL = "https://api.nasdaq.com/api/screener/stocks?download=true"


def _num(txt):
    if txt is None or txt == "":
        return None
    if isinstance(txt, (int, float)):
        return float(txt)
    neg = "(" in txt
    v = re.sub(r"[^0-9.]", "", txt)
    if not v:
        return None
    try:
        x = float(v)
    except ValueError:
        return None
    return -x if neg else x


def all_stocks(market="all"):
    """Snapshot of every US listing, or one venue via market="nasdaq"
    (the screener filters server-side; rows carry no exchange field)."""
    global _cache
    market = "nasdaq" if str(market).lower() == "nasdaq" else "all"
    now = time.time()
    with _lock:
        hit = _cache.get(market) if isinstance(_cache, dict) else None
        if hit and now - hit[0] < 5 * 60:
            return hit[1]
    url = _URL + ("&exchange=NASDAQ" if market == "nasdaq" else "")
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        d = json.loads(r.read(30_000_000).decode(errors="replace"))
    rows = (d.get("data") or {}).get("rows") or []
    out = []
    for r in rows:
        sym = (r.get("symbol") or "").strip().upper()
        if not sym:
            continue
        pct = _num(r.get("pctchange"))
        out.append({
            "symbol": sym,
            "name": r.get("name") or "",
            "px": _num(r.get("lastsale")),
            "chg": _num(r.get("netchange")),
            "pct": pct,
            "volume": _num(r.get("volume")),
            "cap": _num(r.get("marketCap")),
            "country": r.get("country") or "",
            "sector": r.get("sector") or "",
            "exchange": (r.get("exchange") or "").upper(),
        })
    asof = ((d.get("data") or {}).get("asof")
            or ((d.get("data") or {}).get("table") or {}).get("asof") or "")
    payload = {"source": "live", "asof": asof, "count": len(out), "rows": out,
               "market": market, "fetched": int(now)}
    with _lock:
        if not isinstance(_cache, dict):
            _cache = {}                       # old tuple/None sentinel: start fresh
        _cache[market] = (now, payload)
    return payload

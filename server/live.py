#!/usr/bin/env python3
"""
Live data layer — real market data from free public endpoints, no API keys.

Providers:
  CNBC quote API       batched real-time quotes for stocks, indices, FX,
                       treasuries, crypto and front-month futures
  Nasdaq chart API     real daily OHLCV history for US-listed stocks
  Coinbase Exchange    real daily OHLCV candles for BTC/ETH
  Frankfurter (ECB)    real daily FX closes + full history
  Treasury.gov         official daily yield-curve CSV (real rates history)

Every provider degrades independently: a failure leaves that symbol on the
simulated path (anchored to the last live value) and backs off politely.
"""

import math
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta

import market_data as md

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36")

CNBC_URL = ("https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol"
            "?symbols={syms}&requestMethod=itv&noform=1&partnerId=2&fund=1&exthrs=1&output=json")

# instrument symbol -> CNBC quote symbol (None / missing = no live quote)
CNBC_MAP = {
    # ETFs (liquid, plain tickers on both CNBC and Nasdaq; assetclass=etf)
    **{s: s.split()[0] for s in list(md.UNIVERSE) if s.endswith("US Equity") and md.UNIVERSE[s].sector == "ETF"},
    # US equities (plain tickers)
    **{s: s.split()[0] for s in list(md.UNIVERSE) if s.endswith("US Equity")},
    # international equities (formats verified live; missing entries stay sim)
    "ASML NA Equity": "ASML.AS", "MC FP Equity": "MC-FR", "TTE FP Equity": "TTE-FR",
    "SIE GY Equity": "SIE.DE", "SAP GY Equity": "SAP.DE", "BMW GY Equity": "BMW.DE",
    "SHEL LN Equity": "SHEL.L", "HSBA LN Equity": "HSBA.L", "AZN LN Equity": "AZN.L",
    "NESN SW Equity": "NESN-CH", "700 HK Equity": "0700.HK", "9988 HK Equity": "9988.HK",
    "6758 JT Equity": "6758.T", "7203 JT Equity": "7203.T", "005930 KS Equity": "005930.KS",
    "BHP AU Equity": "BHP.AU", "CBA AU Equity": "CBA.AU", "RELIANCE IN Equity": "RELIANCE-IN",
    # indices
    "SPX Index": ".SPX", "INDU Index": ".DJI", "CCMP Index": ".IXIC", "RTY Index": ".RUT",
    "VIX Index": ".VIX", "TSX Index": ".GSPTSE", "IBOV Index": ".BVSP", "MEXBOL Index": ".MXX",
    "UKX Index": ".FTSE", "DAX Index": ".GDAXI", "CAC Index": ".FCHI", "SX5E Index": ".STOXX50E",
    "SMI Index": ".SSMI", "IBEX Index": ".IBEX", "NKY Index": ".N225", "HSI Index": ".HSI",
    "SHCOMP Index": ".SHCMP", "KOSPI Index": ".KS11", "TWSE Index": ".TWII",
    "SENSEX Index": ".BSESN", "AS51 Index": ".AXJO",
    # FX (XXX= style; crosses direct)
    "EURUSD Curncy": "EUR=", "GBPUSD Curncy": "GBP=", "USDJPY Curncy": "JPY=",
    "USDCHF Curncy": "CHF=", "AUDUSD Curncy": "AUD=", "NZDUSD Curncy": "NZD=",
    "USDCAD Curncy": "CAD=", "USDCNH Curncy": "CNH=", "USDMXN Curncy": "MXN=",
    "USDTRY Curncy": "TRY=", "EURJPY Curncy": "EURJPY=", "EURGBP Curncy": "EURGBP=",
    # dollar index + UK gilt yield (codes verified against the live feed)
    "DXY Curncy": ".DXY", "GUKG10 Index": "UK10Y",
    # commodities front-month futures
    "CL1 Comdty": "@CL.1", "CO1 Comdty": "@LCO.1", "NG1 Comdty": "@NG.1",
    "GC1 Comdty": "@GC.1", "SI1 Comdty": "@SI.1", "HG1 Comdty": "@HG.1",
    "PL1 Comdty": "@PL.1",
    # crypto
    "XBTUSD Curncy": "BTC=", "ETHUSD Curncy": "ETH=",
    # treasuries
    "USGG3M Index": "US3M", "USGG2YR Index": "US2Y", "USGG5YR Index": "US5Y",
    "USGG10YR Index": "US10Y", "USGG30YR Index": "US30Y",
}

_lock = threading.RLock()
_cnbc_cache = {}       # fetched cycle results
_fail_until = {}       # sym -> epoch until which we don't retry
_hist_cache = {}       # (sym, range) -> (ts, bars, source)
_curve_cache = {}      # treasury curve: (ts, {tenor: bars})


def _http(url, timeout=6, headers=None):
    h = {"User-Agent": UA, "Accept": "*/*"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(20_000_000).decode("utf-8", "replace")   # cap: no unbounded reads


def _num(s):
    """'7,722.72' / '+1.02%' / '4.827%' -> float or None."""
    if s is None:
        return None
    s = str(s).replace(",", "").replace("%", "").replace("+", "").strip()
    try:
        v = float(s)
        return v if math.isfinite(v) else None
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# CNBC batch quotes
# ---------------------------------------------------------------------------

def fetch_cnbc(cnbc_syms):
    """Batched CNBC quotes -> {cnbc_sym: {last, prev, open, high, low, vol, name}}."""
    out = {}
    syms = list(cnbc_syms)
    for i in range(0, len(syms), 20):
        chunk_syms = syms[i:i + 20]
        chunk = "|".join(chunk_syms)
        try:
            import json
            data = json.loads(_http(CNBC_URL.format(syms=chunk)))
            rows = data["FormattedQuoteResult"]["FormattedQuote"]
            if isinstance(rows, dict):
                rows = [rows]
        except Exception:
            continue
        for q in rows:
            last = _num(q.get("last"))
            if last is None or last <= 0:
                continue
            out[q.get("symbol")] = {
                "exchange": q.get("exchange") or "",
                "country": q.get("countryCode") or "",
                "last": last,
                "prev": _num(q.get("previous_day_closing")),
                "open": _num(q.get("open")),
                "high": _num(q.get("high")),
                "low": _num(q.get("low")),
                "vol": _num(q.get("volume_alt")) if _num(q.get("volume")) is None else _num(q.get("volume")),
                "name": q.get("name") or "",
                "pe": _num(q.get("pe")),
                "cap": _cap_num(q.get("mktcapView")),
                "div": _num(q.get("dividend")),
            }
            emq = q.get("ExtendedMktQuote") or {}
            if isinstance(emq, dict) and _num(str(emq.get("last") or "").replace("$", "")) is not None:
                out[q.get("symbol")]["ext"] = {
                    "last": _num(str(emq.get("last")).replace("$", "").replace(",", "")),
                    "chg": str(emq.get("change") or ""),
                }
        # alias requested symbols to their returned rows (share-class styles
        # differ: user asks BRK-B, CNBC echoes BRK.B)
        import re as _re
        norm = lambda x: _re.sub(r"[.\-]", "", x or "").upper()
        for rs in chunk_syms:
            rn = norm(rs)
            if not rn or rs in out:
                continue
            for k, v in out.items():
                if norm(k) == rn:
                    out[rs] = v
                    break
        time.sleep(0.15)          # polite pacing between chunks
    return out


def _cap_num(s):
    """'4.87T' / '512.3B' / '980.5M' -> float or None."""
    if not s:
        return None
    m = re.match(r"([\d.]+)\s*([TBM])", str(s).strip())
    if not m:
        return _num(s)
    mult = {"T": 1e12, "B": 1e9, "M": 1e6}[m.group(2)]
    try:
        return float(m.group(1)) * mult
    except ValueError:
        return None


def apply_quote(sym, d):
    """Push one live quote into an instrument (adopt first time, converge after)."""
    ins = md.UNIVERSE.get(sym)
    if not ins:
        return
    px = d["last"]
    if d.get("ext"):
        with md._lock:
            ins.ext = {"last": round(d["ext"]["last"], ins.dec),
                       "chg": d["ext"].get("chg") or "", "ts": time.time()}
    with md._lock:
        ins.lpe = d.get("pe")
        ins.lcap = d.get("cap")
        ins.ldiv = d.get("div")
    with md._lock:
        if ins.source == "sim":
            # first live adoption: adopt the full session picture
            ins.px = round(px, ins.dec)
            if d.get("prev"):
                ins.prev_close = round(d["prev"], ins.dec)
            if d.get("open"):
                ins.open = round(d["open"], ins.dec)
            hi = d.get("high") or max(ins.high, ins.px)
            lo = d.get("low") or min(ins.low, ins.px)
            ins.high = round(max(hi, ins.px), ins.dec)
            ins.low = round(min(lo, ins.px), ins.dec)
            if d.get("vol"):
                ins.volume = int(d["vol"])
            ins.vwap = round((ins.high + ins.low + 2 * ins.px) / 4, ins.dec)
            ins.source = "live"
        else:
            # live-only: quotes snap exactly to the real print (no smoothing)
            ins.px = round(px, ins.dec) if md.LIVE_ONLY \
                else round(ins.px + (px - ins.px) * 0.85, ins.dec)
            # session rollover: the feed's previous close changed ⇒ a new day
            # started. Without this, chg/high/low/volume keep compounding the
            # whole time the server runs — multi-day drift shown as "today".
            new_prev = round(d["prev"], ins.dec) if d.get("prev") else None
            if new_prev and ins.prev_close and new_prev != ins.prev_close:
                ins.prev_close = new_prev
                ins.open = round(d.get("open") or px, ins.dec)
                ins.high = round(max(d.get("high") or px, ins.px), ins.dec)
                ins.low = round(min(d.get("low") or px, ins.px), ins.dec)
                if d.get("vol"):
                    ins.volume = int(d["vol"])
            else:
                ins.high = max(ins.high, ins.px)
                ins.low = min(ins.low, ins.px)
                if d.get("vol"):
                    ins.volume = max(ins.volume, int(d["vol"]))
            ins.source = "live"
        ins.ts = time.time()


def derive_crosses():
    """Recompute synthetic crosses (AUDJPY-style) from live USD legs."""
    with md._lock:
        for sym, ins in list(md.UNIVERSE.items()):
            if not sym.endswith("Curncy") or len(sym.split()[0]) != 6:
                continue
            if sym in CNBC_MAP or ins.kind != "fx":
                continue
            code = sym.split()[0]
            va = md._usd_value(md.UNIVERSE[md._usd_leg(code[:3])]) if md._usd_leg(code[:3]) else (1.0 if code[:3] == "USD" else None)
            vb = md._usd_value(md.UNIVERSE[md._usd_leg(code[3:])]) if md._usd_leg(code[3:]) else (1.0 if code[3:] == "USD" else None)
            if va and vb:
                px = round(va / vb, ins.dec)
                if ins.source == "sim":
                    ratio = px / ins.px if ins.px else 1.0
                    ins.prev_close = round(ins.prev_close * ratio, ins.dec)
                    ins.open = round(ins.open * ratio, ins.dec)
                    ins.high = round(ins.high * ratio, ins.dec)
                    ins.low = round(ins.low * ratio, ins.dec)
                    ins.px = px
                    ins.source = "calc"
                else:
                    ins.px = round(ins.px + (px - ins.px) * 0.85, ins.dec)
                    ins.high = max(ins.high, ins.px)
                    ins.low = min(ins.low, ins.px)
                    ins.source = "calc"
                ins.ts = time.time()


def poll():
    """One full live-refresh cycle over the whole mapped universe."""
    now = time.time()
    todo = []
    # snapshot: discover() may insert into CNBC_MAP from a request thread
    for sym, csym in list(CNBC_MAP.items()):
        if sym not in md.UNIVERSE:
            continue
        if md.DATA_MODE == "sim":
            return
        if _fail_until.get(sym, 0) > now:
            continue
        todo.append((sym, csym))
    if not todo:
        return
    results = fetch_cnbc([c for _, c in todo])
    hit = 0
    for sym, csym in todo:
        d = results.get(csym)
        if d:
            apply_quote(sym, d)
            _fail_until.pop(sym, None)
            hit += 1
        else:
            _fail_until[sym] = now + 300        # unknown/bad symbol: back off 5 min
    derive_crosses()
    return hit


# ---------------------------------------------------------------------------
# Real history
# ---------------------------------------------------------------------------

_SYM_BY_TICKER = None


def _sym_by_ticker():
    """(nasdaq ticker, assetclass) -> 'SYM US Equity', built on first use."""
    global _SYM_BY_TICKER
    if _SYM_BY_TICKER is None:
        m = {}
        for sym, csym in list(CNBC_MAP.items()):
            ins = md.UNIVERSE.get(sym)
            if not ins or not sym.endswith("US Equity"):
                continue
            if csym and re.fullmatch(r"[A-Z]+", csym):
                m[(csym, "etf" if ins.sector == "ETF" else "stocks")] = sym
        _SYM_BY_TICKER = m
    return _SYM_BY_TICKER


def _patch_today(ticker, assetclass, bars):
    """Nasdaq's chart API runs a day behind its own quote feed — today's bar
    only lands in the daily list late in the evening. The live quote already
    carries the real current session OHLCV, so extend the series with it.
    Real data only: no fresh quote for the name, no patch."""
    if not bars or bars[-1][0] >= date.today().isoformat():
        return                                  # source already has this session
    sym = _sym_by_ticker().get((str(ticker), assetclass))
    ins = md.UNIVERSE.get(sym) if sym else None
    if ins is None or ins.source == "sim" or not getattr(ins, "ts", 0):
        return
    if time.time() - ins.ts > 900:
        return                                  # quote snapshot is stale
    et = datetime.now(md.ET)
    if et.weekday() >= 5 or (et.hour, et.minute) < (9, 25):
        return                                  # no regular session yet today
    o, h, l, c, v = ins.open, ins.high, ins.low, ins.px, ins.volume
    if not (o and h and l and c and v):
        return
    if v == bars[-1][5]:
        return                                  # quote still shows the last bar's session
    bars.append([date.today().isoformat(), o, h, l, c, int(v)])


def nasdaq_history(ticker, days=400, assetclass="stocks"):
    """Real daily OHLCV for a US-listed ticker via Nasdaq's chart API."""
    to = date.today()
    frm = to - timedelta(days=int(days * 1.6))
    ticker = urllib.parse.quote(str(ticker), safe="")
    url = (f"https://api.nasdaq.com/api/quote/{ticker}/chart?assetclass={urllib.parse.quote(assetclass)}"
           f"&fromdate={frm.isoformat()}&todate={to.isoformat()}")
    import json
    data = json.loads(_http(url, timeout=8, headers={"Accept": "application/json"}))
    rows = (data.get("data") or {}).get("chart") or []
    bars = []
    for r in rows:
        z = r.get("z") or {}
        try:
            d = datetime.strptime(z["dateTime"], "%m/%d/%Y").strftime("%Y-%m-%d")
            o, h, l, c = (float(z["open"]), float(z["high"]), float(z["low"]), float(z["close"]))
            v = int(str(z.get("volume") or "0").replace(",", "") or 0)
            bars.append([d, o, h, l, c, v])
        except (KeyError, TypeError, ValueError):
            continue
    _patch_today(ticker, assetclass, bars)
    return bars


def coinbase_history(product="BTC-USD", days=350):
    """Real daily OHLCV candles from Coinbase Exchange."""
    import json
    data = json.loads(_http(f"https://api.exchange.coinbase.com/products/{product}/candles?granularity=86400"))
    bars = []
    for c in data:                       # [time, low, high, open, close, volume]
        t, lo, hi, o, cl, v = c
        d = datetime.utcfromtimestamp(t).strftime("%Y-%m-%d")
        bars.append([d, o, hi, lo, cl, round(v, 2)])
    return sorted(bars)


def frankfurter_history(base, target, days=1300):
    """Real daily FX closes (ECB) -> synthesized OHLC bars."""
    import json
    start = (date.today() - timedelta(days=int(days * 1.75))).isoformat()
    url = f"https://api.frankfurter.dev/v1/{start}..?base={base}&symbols={target}"
    data = json.loads(_http(url, timeout=8))
    rates = data.get("rates") or {}
    bars = []
    prev = None
    for d in sorted(rates):
        c = rates[d].get(target)
        if c is None:
            continue
        o = prev if prev is not None else c
        bars.append([d, o, max(o, c) * 1.0006, min(o, c) * 0.9994, c, 0])
        prev = c
    return bars


def treasury_curve():
    """Official daily yield-curve CSV -> {tenor: bars} for 3M/2Y/5Y/10Y/30Y."""
    with _curve_lock:                     # single-flight: two yearly CSVs, once
        return _treasury_curve_locked()


def _treasury_curve_locked():
    hit = _curve_cache.get("curve")
    now = time.time()
    if hit and now - hit[0] < 3600:
        return hit[1]
    want = {"3 Mo": "3M", "2 Yr": "2Y", "5 Yr": "5Y", "10 Yr": "10Y", "30 Yr": "30Y"}
    out = {v: [] for v in want.values()}
    for year in (date.today().year, date.today().year - 1):
        try:
            url = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
                   f"daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve"
                   f"&field_tdr_date_value={year}&page&_format=csv")
            text = _http(url, timeout=10)
        except Exception:
            continue
        lines = text.strip().splitlines()
        if len(lines) < 2:
            continue
        head = [h.strip('"') for h in lines[0].split(",")]
        idx = {head[i]: i for i in range(len(head))}
        for line in lines[1:]:
            cells = [c.strip('"') for c in line.split(",")]
            try:
                d = datetime.strptime(cells[idx["Date"]], "%m/%d/%Y").strftime("%Y-%m-%d")
            except (KeyError, ValueError):
                continue
            for col, tenor in want.items():
                if col in idx:
                    v = _num(cells[idx[col]])
                    if v is not None:
                        out[tenor].append([d, v, v, v, v, 0])
    for tenor in out:
        out[tenor].sort()
    _curve_cache["curve"] = (now, out)
    return out


def _us_stock(sym):
    csym = CNBC_MAP.get(sym)
    return csym if csym and re.fullmatch(r"[A-Z]+", csym) and sym.endswith("US Equity") else None


def nasdaq_intraday(ticker, assetclass="stocks"):
    """Real 1-minute intraday line for a US-listed ticker (Nasdaq chart API,
    latest session 4:00 AM ET through late trading). Price-only series —
    o/h/l mirror the print, volume is unknown per-minute."""
    import json
    ticker = urllib.parse.quote(str(ticker), safe="")
    url = (f"https://api.nasdaq.com/api/quote/{ticker}/chart"
           f"?assetclass={urllib.parse.quote(assetclass)}")
    data = json.loads(_http(url, timeout=8, headers={"Accept": "application/json"}))
    rows = (data.get("data") or {}).get("chart") or []
    bars = []
    for r in rows:
        try:
            ts = int(r["x"]) // 1000                # epoch ms -> s
            val = float(r["y"])
        except (KeyError, TypeError, ValueError):
            continue
        bars.append([ts, val, val, val, val, 0])
    return bars


def dxy_history(days=1350):
    """Dollar-index history computed from live ECB legs with the published
    DXY formula (50.14348112 × EURUSD^-0.576 × USDJPY^0.136 × GBPUSD^-0.119
    × USDCAD^0.091 × USDSEK^0.042 × USDCHF^0.036). Real inputs, computed
    index — the chart labels it SYNTH."""
    import json
    start = (date.today() - timedelta(days=int(days * 1.75))).isoformat()
    url = f"https://api.frankfurter.dev/v1/{start}..?base=USD&symbols=EUR,JPY,GBP,CAD,SEK,CHF"
    data = json.loads(_http(url, timeout=10))
    rates = data.get("rates") or {}
    bars = []
    prev = None
    for d in sorted(rates):
        r = rates[d]
        try:
            eur, jpy = float(r["EUR"]), float(r["JPY"])
            gbp, cad = float(r["GBP"]), float(r["CAD"])
            sek, chf = float(r["SEK"]), float(r["CHF"])
        except (KeyError, TypeError, ValueError):
            continue
        x = (50.14348112 * eur ** 0.576 * jpy ** 0.136 * gbp ** 0.119
             * cad ** 0.091 * sek ** 0.042 * chf ** 0.036)
        o = prev if prev is not None else x
        bars.append([d, o, max(o, x), min(o, x), x, 0])
        prev = x
    return bars


def history(sym, rng):
    """Real bars for a chart range, or None to fall back.

    1D intraday: US stocks/ETFs via Nasdaq's chart API (1-minute, latest
    session), crypto via Coinbase Exchange candles. 5D intraday only has
    a real source for crypto — other classes return None and the client
    falls back to real daily bars with an honest label."""
    if rng in ("1D", "5D"):
        ins = md.UNIVERSE.get(sym)
        if ins and ins.kind == "crypto":
            product = "BTC-USD" if sym.startswith("XBT") else "ETH-USD"
            gran, n = (900, 96) if rng == "1D" else (3600, 120)
            now = time.time()
            key = (sym, rng)
            hit = _hist_cache.get(key)
            if hit and now - hit[0] < 60:
                return hit[1], hit[2]
            try:
                bars = coinbase_candles(product, gran, n)
            except Exception:
                return None
            if bars and len(bars) >= 10:
                _hist_cache[key] = (now, bars, "live-coinbase")
                return bars, "live-coinbase"
            return None
        if rng == "1D":
            t = _us_stock(sym)
            if t:
                now = time.time()
                key = (sym, "1D")
                hit = _hist_cache.get(key)
                if hit and now - hit[0] < 60:
                    return hit[1], hit[2]
                assetclass = "etf" if ins.sector == "ETF" else "stocks"
                try:
                    bars = nasdaq_intraday(t, assetclass=assetclass)
                except Exception:
                    return None
                if bars and len(bars) >= 10:
                    _hist_cache[key] = (now, bars, "live-nasdaq-intraday")
                    return bars, "live-nasdaq-intraday"
        return None                            # no real intraday feed for this class
    now = time.time()
    key = (sym, rng)
    hit = _hist_cache.get(key)
    ttl = 600
    if hit and now - hit[0] < ttl:
        return hit[1], hit[2]
    bars = None
    src_label = "live"
    kind = md.UNIVERSE[sym].kind if sym in md.UNIVERSE else "?"
    try:
        if kind == "eq":
            t = _us_stock(sym)
            if t:
                assetclass = "etf" if md.UNIVERSE[sym].sector == "ETF" else "stocks"
                bars = nasdaq_history(t, days=380 if rng in ("1M", "3M") else 1350,
                                      assetclass=assetclass)
        elif kind == "crypto":
            prod = "BTC-USD" if sym.startswith("XBT") else "ETH-USD"
            bars = coinbase_history(prod)
        elif kind == "fx" and sym in CNBC_MAP:
            code = sym.split()[0]
            if code == "DXY":
                bars = dxy_history(days=380 if rng in ("1M", "3M") else 1350)
                src_label = "synth-dxy"            # computed from live ECB legs
            else:
                bars = frankfurter_history(code[:3], code[3:], days=380 if rng in ("1M", "3M") else 1350)
        elif kind == "rate" and sym.startswith("USGG"):
            tenor = {"USGG3M": "3M", "USGG2YR": "2Y", "USGG5YR": "5Y",
                     "USGG10YR": "10Y", "USGG30YR": "30Y"}[sym.split()[0]]
            curve = treasury_curve().get(tenor) or []
            bars = curve[-1350:]
    except Exception:
        bars = None
    if not bars or len(bars) < 10:
        return None
    need = {"1M": 21, "3M": 64, "6M": 128, "1Y": 252, "2Y": 504, "5Y": 1000}.get(rng, 252)
    bars = bars[-need:] if len(bars) > need else bars
    _hist_cache[key] = (now, bars, src_label)
    return bars, src_label


# ---------------------------------------------------------------------------
# REAL trade tape and order book (Coinbase Exchange — no API key, crypto only)
# ---------------------------------------------------------------------------

def coinbase_trades(product="BTC-USD", limit=40):
    """REAL trade prints from Coinbase Exchange (newest first)."""
    import json
    data = json.loads(_http(
        f"https://api.exchange.coinbase.com/products/{product}/trades?limit={limit}"))
    out = []
    for t in data:
        try:
            out.append({"ts": t.get("time"), "px": float(t.get("price")),
                        "size": float(t.get("size")), "side": t.get("side")})
        except (KeyError, IndexError, ValueError, TypeError):
            continue
    return out


def coinbase_book(product="BTC-USD", depth=8):
    """REAL level-2 order book top from Coinbase Exchange."""
    import json
    data = json.loads(_http(
        f"https://api.exchange.coinbase.com/products/{product}/book?level=2"))
    return {
        "bids": [[float(px), float(sz)] for px, sz, _ in data["bids"][:depth]],
        "asks": [[float(px), float(sz)] for px, sz, _ in data["asks"][:depth]],
    }


def real_tape(sym):
    """Real trade prints where a free source exists (crypto only, for now)."""
    ins = md.UNIVERSE.get(sym)
    if not ins or ins.kind != "crypto":
        return None
    return coinbase_trades("BTC-USD" if sym.startswith("XBT") else "ETH-USD")


def real_book(sym):
    ins = md.UNIVERSE.get(sym)
    if not ins or ins.kind != "crypto":
        return None
    return coinbase_book("BTC-USD" if sym.startswith("XBT") else "ETH-USD")


# ---------------------------------------------------------------------------
# REAL news headlines (free RSS: CNBC wire + Google News — no API key)
# ---------------------------------------------------------------------------

CNBC_TOP_RSS = ("https://search.cnbc.com/rs/search/combinedcms/view.xml"
                "?partnerId=wrss01&id=100003114")
GOOGLE_NEWS_RSS = ("https://news.google.com/rss/search?q={q}"
                   "&hl=en-US&gl=US&ceid=US:en")
_RSS_CACHE = {}


_WIRE_RULES = [                                   # ordered: most specific first
    ("CRYPTO", ("BITCOIN", "CRYPTO", "ETHEREUM", "ETHER", "XRP", "SOLANA",
                "COINBASE", "BLOCKCHAIN", "STABLECOIN", "TOKEN")),
    ("CMDTY", ("OIL", "CRUDE", "OPEC", "GOLD", "SILVER", "COPPER", "WHEAT",
               "NATURAL GAS", "COMMODIT", "COFFEE")),
    ("FX", ("DOLLAR", "EURO ", "EUROS", "YEN", "YUAN", "POUND", "CURRENCY",
            "CURRENCIES", "FOREX")),
    ("RATES", ("FED ", " FED", "FOMC", "POWELL", "RATE CUT", "RATE HIKE",
               "INTEREST RATE", "TREASURY YIELD", "TREASURYS", "YIELDS", " BOND",
               "BOND MARKET", " BONDS", "CURVE")),
    ("MACRO", ("INFLATION", "CPI", "PCE", "GDP", "JOBS REPORT", "JOBS DATA",
               "NONFARM", "UNEMPLOYMENT", "RETAIL SALES", "CONSUMER",
               "RECESSION", " ECONOMY", "ECONOMIC", "PPI", "JOBLESS")),
    ("EQ", ("EARNINGS", "EPS", " IPO", "MERGER", "ACQUISITION", "BUYOUT",
            "SHARES OF", "UPGRADE", "DOWNGRADE", " CEO", "LAYOFF",
            "GUIDANCE", "PROFIT", "QUARTERLY", " REVENUE")),
]

def _classify(headline):
    """Map a headline onto the wire chips (MKT/EQ/FX/CMDTY/RATES/CRYPTO/
    MACRO) by keyword — honest bucketing of the headline text, default MKT."""
    h = " " + (headline or "").upper() + " "
    for cat, words in _WIRE_RULES:
        if any(w in h for w in words):
            return cat
    return "MKT"


def _rss_items(url, source_default, maxitems=60):
    """Parse an RSS feed into {ts, source, headline, link} — cached 60s."""
    import email.utils
    import xml.etree.ElementTree as ET
    now = time.time()
    hit = _RSS_CACHE.get(url)
    if hit and now - hit[0] < 60:
        return hit[1]
    # bounded: per-symbol news views would otherwise grow the dict forever
    if len(_RSS_CACHE) > 200:
        for k, (t, _) in list(_RSS_CACHE.items()):
            if now - t > 60:
                _RSS_CACHE.pop(k, None)
        while len(_RSS_CACHE) > 200:
            _RSS_CACHE.pop(next(iter(_RSS_CACHE)))
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                               "Accept": "application/rss+xml, application/xml, text/xml"})
    with urllib.request.urlopen(req, timeout=8) as r:
        raw = r.read(5_000_000)
    if b"<!ENTITY" in raw:
        # xml.etree does not limit entity expansion — refuse DTDs outright
        # rather than give a poisoned feed a billion-laughs hang
        raise ValueError("rss: entity declarations rejected")
    root = ET.fromstring(raw)
    out = []
    for it in root.findall(".//item"):
        title = (it.findtext("title") or "").strip()
        if not title:
            continue
        ts = 0
        pub = it.findtext("pubDate")
        if pub:
            try:
                ts = int(email.utils.parsedate_to_datetime(pub).timestamp())
            except Exception:
                ts = 0
        src = (it.findtext("source") or source_default)[:12]
        out.append({"ts": ts, "source": src, "headline": title,
                    "category": _classify(title),
                    "link": (it.findtext("link") or "").strip()})
        if len(out) >= maxitems:
            break
    _RSS_CACHE[url] = (now, out)
    return out


def real_news(symbol=None, query=None):
    """REAL headlines: per-ticker or search via Google News, else CNBC's wire."""
    if query:
        url = GOOGLE_NEWS_RSS.format(q=urllib.parse.quote(f"{query} when:7d"))
        return _rss_items(url, "GOOGLE", 60)
    if symbol:
        t = symbol.split(" ")[0]
        url = GOOGLE_NEWS_RSS.format(q=urllib.parse.quote(f"{t} when:30d"))
        return _rss_items(url, "GOOGLE", 40)
    return _rss_items(CNBC_TOP_RSS, "CNBC", 40)


# ---------------------------------------------------------------------------
# SEC company master: ticker ↔ name for every US-listed operating company
# (https://www.sec.gov/files/company_tickers.json — free, no key, daily refresh)
# ---------------------------------------------------------------------------

_SEC = {"data": None, "ts": 0.0}
# SEC's fair-access policy requires contact info in the User-Agent (https://www.sec.gov/os/access-edgar).
# Set SEC_USER_AGENT="Your Name you@example.com" — the placeholder below may be throttled or refused.
SEC_UA = {"User-Agent": os.environ.get("SEC_USER_AGENT", "BloombergTerminal educational research contact@example.com")}
_sec_lock = threading.Lock()
_curve_lock = threading.Lock()


def _sec_master():
    import json
    with _sec_lock:                       # single-flight: one download, others wait for the cache
        now = time.time()
        if _SEC["data"] and now - _SEC["ts"] < 86400:
            return _SEC["data"]
        req = urllib.request.Request("https://www.sec.gov/files/company_tickers.json",
                                     headers=SEC_UA)
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = json.loads(r.read(30_000_000).decode())
        data = {v["ticker"].upper(): {"title": v["title"].upper(), "cik": v["cik_str"]}
                for v in raw.values()}
        _SEC["data"], _SEC["ts"] = data, now
        return data


def sec_name_matches(query, limit=6):
    """SEC-registered companies whose ticker or name contains every query part."""
    data = _sec_master()
    if not data:
        return []
    parts = [t for t in re.findall(r"[A-Z0-9]+", query.upper()) if len(t) >= 2]
    if not parts:
        return []
    out = []
    for tkr, m in data.items():
        title = m["title"]
        if all(p == tkr or p in title or tkr.startswith(p) for p in parts):
            out.append({"ticker": tkr, "title": title})
        if len(out) >= limit * 4:
            break
    out.sort(key=lambda x: (len(x["title"]), x["ticker"]))
    return out[:limit]


def sec_exact(ticker):
    m = _sec_master().get(ticker.upper())
    return {"ticker": m["ticker"], "title": m["title"]} if m else None


def coinbase_candles(product="BTC-USD", granularity=900, n=96):
    """REAL intraday candles from Coinbase Exchange (no API key).
    granularity in seconds (900 = 15m, 3600 = 1h). Ascending
    [t, o, h, l, c, v] bars, newest `n` kept."""
    import json
    data = json.loads(_http(
        f"https://api.exchange.coinbase.com/products/{product}/candles?granularity={granularity}"))
    rows = []
    for c in data:
        try:
            rows.append([int(c[0]), float(c[3]), float(c[2]), float(c[1]), float(c[4]), float(c[5])])
        except (IndexError, ValueError, TypeError):
            continue
    return sorted(rows)[-n:]

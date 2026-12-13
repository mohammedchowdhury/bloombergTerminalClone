"""Full-market ALPHA scan — rank every NASDAQ-listed name with the terminal's
factor model (12-1 momentum, trend stack, low vol, volume quality, value,
52-week position — same weights as the ALPHA screen's METHOD box).

Why a server module: ranking needs ~1Y of daily bars per name, and the browser
cannot fetch 3,000+ histories. This module pulls each name's bars once from
Nasdaq's chart API, caches them on disk (server/data/alpha_cache, 12h TTL), and
scores in-process. The first scan runs in a daemon thread over several minutes
and publishes partial rankings as it goes; later scans read mostly-warm caches
and finish in seconds. Failures (delisted pages, throttling) are counted, never
fatal: a scan always returns the best ranking it has so far.

Scoring discipline: each factor is percentile-ranked across the universe —
LOW VOL inverted so low sigma scores high, VALUE blended from per-component
ranks (inverse P/E, yield) so a datum only competes with names that have it —
and a factor is computed only when the name has the full window its METHOD-box
definition claims; anything shorter scores a neutral 50 rather than a
different-measurement number. The finished ranking (plus the in-sample
momentum-quintile strip and per-name rank deltas) is persisted per market to
server/data/alpha_last.json and reloaded on boot, so a restart never throws
away a multi-minute scan.

The same pass also classifies each name against Qullamaggie's (Kristjan
Kullamägi) publicly documented swing setups — trend template gate, momentum
burst, breakout / flat top, pullback, high tight flag — published as the
"qull" list for the QULL screen (_qull below for the exact criteria).

Educational research tool — not investment advice.
"""
import json
import math
import os
import re
import sys
import threading
import time
import traceback
from collections import deque
from pathlib import Path

import market_data as md
from live import nasdaq_history
import screener_all

_LOCK = threading.Lock()
_FILE_LOCK = threading.Lock()     # serializes read-modify-write of the JSON stores
_THREAD = {"obj": None}

WEIGHTS = {"mom": 0.30, "trd": 0.20, "low": 0.10, "vlq": 0.10, "val": 0.20, "hi": 0.10}
POOL = 6                     # concurrent chart-API fetches
BAR_TTL = 12 * 3600          # daily bars are stale after half a day
TOP_N = 300                  # rows published to clients
BUDGET_S = 20 * 60           # hard wall clock for one scan pass
_ABORT_AFTER_FAILS = 80      # first N attempts mostly failing ⇒ upstream trouble

_CACHE_DIR = Path(__file__).resolve().parent / "data" / "alpha_cache"
_LAST_FILE = Path(__file__).resolve().parent / "data" / "alpha_last.json"
_HIST_FILE = Path(__file__).resolve().parent / "data" / "alpha_hist.json"

_AUTO = {"enabled": False, "next": 0.0}   # nightly cache+ranking refresh

_STATE = {
    "running": False, "market": None, "done": 0, "total": 0, "failed": 0,
    "started": 0.0, "finished": 0.0, "error": None, "results": [],
    "asof": "", "quintiles": None, "weights": WEIGHTS, "qull": [], "para": [],
    "backtest": None, "qbt": None,
    "prevRanks": {},         # sym -> rank at the previous completed scan (never sent to clients)
}


def state():
    with _LOCK:
        st = {k: v for k, v in _STATE.items() if k != "prevRanks"}
        st["results"] = list(_STATE["results"])
        st["qull"] = list(_STATE["qull"])
        st["para"] = list(_STATE["para"])
        st["auto"] = dict(_AUTO)
        return st


def start(market="nasdaq"):
    """Kick off a fresh scan in a daemon thread. No-op while one is running."""
    market = "all" if str(market).lower() == "all" else "nasdaq"
    prev = {}
    try:
        prev = dict(_snapshots().get(market, {}).get("ranks") or {})
    except Exception:
        prev = {}
    with _LOCK:
        # is_alive() is False in the window between thread creation and start(),
        # so a start-grace keeps a second /api/alpha/start from double-launching
        if _STATE["running"] and (time.time() - _STATE["started"] < 10
                                  or (_THREAD["obj"] and _THREAD["obj"].is_alive())):
            return state()
        _STATE.update(running=True, market=market, done=0, total=0, failed=0,
                      started=time.time(), finished=0.0, error=None, results=[],
                      asof="", quintiles=None, qull=[], para=[], prevRanks=prev)
        t = threading.Thread(target=_scan, args=(market,), daemon=True)
        _THREAD["obj"] = t
        try:
            t.start()             # start inside the lock: no create-then-start gap
        except Exception:
            _STATE.update(running=False, error="could not start scan thread")
            raise


# ---------------------------------------------------------------------------
# bars cache (date, close, volume) triples per symbol
# ---------------------------------------------------------------------------

def _cache_path(sym):
    safe = re.sub(r"[^A-Z0-9.-]", "_", sym)[:24]
    return _CACHE_DIR / f"{safe}.json"


def _load_bars(sym):
    p = _cache_path(sym)
    try:
        hit = json.loads(p.read_text())
        # v2 = full OHLCV (the Qullamaggie scanner needs highs/lows; the old
        # close+volume files fail this check and refetch lazily)
        if hit.get("v") == 2 and time.time() - hit.get("t", 0) < BAR_TTL:
            return hit.get("bars") or []
    except Exception:
        pass
    return None


def _store_bars(sym, bars):
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _cache_path(sym).write_text(json.dumps({"v": 2, "t": time.time(), "bars": bars}))
    except Exception:
        pass  # cache is best-effort


def _bars_for(sym):
    """Daily OHLCV bars for a screener symbol; disk cache first, API second.

    ~2Y is fetched (not just the 1Y the factors need) so the walk-forward
    backtest has ~24 monthly rebalances once a name's cache is deep."""
    # screener symbols come from third-party JSON and end up in a URL path —
    # only plain ticker shapes are ever fetchable
    if not isinstance(sym, str) or not re.fullmatch(r"[A-Z0-9.\-]{1,10}", sym):
        return []
    hit = _load_bars(sym)
    if hit is not None:
        return hit
    bars = None
    for assetclass in ("stocks", "etf"):
        try:
            bars = nasdaq_history(sym, days=800, assetclass=assetclass)
        except Exception:
            bars = None
        if bars:
            break
    if not bars or len(bars) < 21:
        return []
    _store_bars(sym, bars)
    return bars


def hover_bars(sym):
    """Cached daily OHLCV for a scanned name — QULL hover previews only.

    Deliberately cache-only (never fetches): every name in the QULL list was
    just scanned, so its bars are on disk; a hover must never trigger a
    network call. Empty list → the preview card shows stats without a chart."""
    return _load_bars((sym or "").upper()) or []


# ---------------------------------------------------------------------------
# the factor model (same math as the ALPHA screen documents)
# ---------------------------------------------------------------------------

def _factors(bars, pe, dy):
    """1Y daily OHLCV bars → raw factor dict, or None if unrankable.

    Every factor is computed only when the name has the full window its
    definition claims — 12-1 momentum and 52-week position need 252 bars,
    low-vol 126, volume quality 63 — because a momentum number measured over
    5 IPO-weeks must not compete with a true 12-month one. Missing factors
    percentile-rank as None and blend as a neutral 50.
    """
    rows = [b for b in bars if len(b) >= 6
            and isinstance(b[4], (int, float)) and b[4] == b[4] and b[4] > 0]
    closes = [b[4] for b in rows]
    vols = [b[5] if isinstance(b[5], (int, float)) and b[5] == b[5] else 0 for b in rows]
    n = len(rows)
    if n < 21:
        return None
    px = closes[-1]

    def ma(k):
        return sum(closes[-k:]) / k if n >= k else None

    ma50, ma200 = ma(50), ma(200)
    px1m = closes[n - 21]
    base12 = closes[n - 252] if n >= 252 else None   # fixed 231-bar gap, or nothing
    mom = (px1m / base12 - 1) * 100 if base12 else None

    pts = of = 0
    if ma50:
        of += 1
        pts += px > ma50
    if ma200:
        of += 1
        pts += px > ma200
    if ma50 and ma200:
        of += 1
        pts += ma50 > ma200
    if px1m > 0:
        of += 1
        pts += px > px1m
    trd = pts / of * 100 if of else None

    if n >= 126:
        rets = [closes[i] / closes[i - 1] - 1 for i in range(n - 126, n)]
        mean = sum(rets) / len(rets)
        sd = math.sqrt(sum((r - mean) ** 2 for r in rets) / len(rets))
        ann_vol = sd * math.sqrt(252) * 100
    else:
        ann_vol = None

    if n >= 63:
        up = tot = 0.0
        for i in range(n - 63, n):
            tot += vols[i]
            if closes[i] >= closes[i - 1]:
                up += vols[i]
        vlq = up / tot * 100 if tot > 0 else None
    else:
        vlq = None

    if n >= 252:
        w = closes[-252:]
        hi52, lo52 = max(w), min(w)
        hi = (px - lo52) / (hi52 - lo52) * 100 if hi52 > lo52 else None
    else:
        hi = None

    adv20 = sum(vols[-20:]) / min(20, n)
    # forward window for the quintile strip: exactly the month momentum skips
    fwd = (px / px1m - 1) * 100 if px1m > 0 else None

    return {"mom": mom, "trd": trd, "annVol": ann_vol, "vlq": vlq,
            "hi": hi, "fwd": fwd, "advUsd": adv20 * px,
            "pe": pe if pe is not None and 0 < pe < 200 else None,
            "dy": dy if dy is not None and dy > 0 else None}


def _pct(v, vals):
    if v is None or v != v:
        return 50
    fin = [x for x in vals if x is not None and x == x]
    if not fin:
        return 50
    return round(sum(1 for x in fin if x < v) / len(fin) * 100)


def _feed_sym(ticker):
    """Built-in universe symbol for a screener ticker, if the live feed has it."""
    for cand in (f"{ticker} US Equity",
                 f"{ticker.replace('.', '-')} US Equity",
                 f"{ticker.replace('-', '.')} US Equity"):
        if cand in md.UNIVERSE:
            return cand
    # foreign listings ride the feed under venue suffixes (ASML NA Equity,
    # 700 HK Equity, NOVOB DC Equity...) — the ticker root still matches
    for sym in md.UNIVERSE:
        if sym.split(" ")[0] == ticker:
            return sym
    return None


# ---------------------------------------------------------------------------
# Qullamaggie-style setup scanner (Kristjan Kullamägi's public swing screens)
# ---------------------------------------------------------------------------

def _sma(vals, k, end=None):
    s = vals if end is None else vals[:end]
    return sum(s[-k:]) / k if len(s) >= k else None


# setup thresholds shared by the live classifier and the historical walk —
# one source of truth so the screen and its backtest can never drift apart
QULL_MIN_PX = 5.0
QULL_MIN_LIQ = 20e6
QULL_SETUP_BONUS = {"BREAKOUT": 100, "HTF": 100, "BURST": 85, "PULLBACK": 70, "FLAT TOP": 60}


def _qull_flags(px, sma20, sma50, sma200, sma200p, sma20p,
                hi52, lo52, hi100, rng5, lo10, volx, g10, g2m):
    """Setups from point-in-time scalars. Returns (tt_checks, tt_pass, setups).

    The single classifier behind both the live screen and the day-walk
    backtest — shared so they can never drift apart."""
    tt = [
        ("px > SMA50", sma50 is not None and px > sma50),
        ("SMA50 > SMA200", None not in (sma50, sma200) and sma50 > sma200),
        ("SMA200 rising", None in (sma200, sma200p) or sma200 > sma200p),
        ("≥30% above 52w low", lo52 > 0 and px >= 1.30 * lo52),
        ("within 25% of 52w high", px >= 0.75 * hi52),
    ]
    tt_pass = all(ok for _, ok in tt)
    setups = []
    if (g10 is not None and g10 >= 20 and sma20 is not None and px > sma20
            and (sma20p is None or sma20 >= sma20p)):
        setups.append("BURST")          # 20%+ in ~2 weeks, riding a rising SMA20
    if tt_pass:
        near_hi = hi100 is not None and px >= 0.97 * hi100
        tight = rng5 is not None and rng5 <= 7
        vol_up = volx is not None and volx >= 1.3
        if near_hi and tight and vol_up:
            setups.append("BREAKOUT")   # tight at highs + volume expansion today
        elif near_hi and tight:
            setups.append("FLAT TOP")   # the same pivot, waiting for expansion
        if (g2m is not None and g2m >= 25 and sma20 and sma20p and sma20 > sma20p
                and px <= sma20 * 1.05 and sma50 is not None and px > sma50
                and lo10 is not None and lo10 <= sma20 * 1.02):
            setups.append("PULLBACK")   # first test of the rising 20 after a run
        if g2m is not None and g2m >= 100 and px >= 0.75 * hi52:
            setups.append("HTF")        # high tight flag: doubled, still holding
    return tt, tt_pass, setups


def _qull(bars, px_live=None):
    """Full OHLCV bars → Qullamaggie setup tags + swing metrics, or None.

    Approximates the screens he shares publicly (qullamaggie.com and his
    streams; community write-ups on DeepVue/UseThinkScript document the same
    numbers): a Minervini-style trend-template gate, then BURST / BREAKOUT /
    FLAT TOP / PULLBACK / HTF tags. Base gates first — sub-$5 names and thin
    liquidity are untradable at his size, so they never reach the setups.
    An approximation of public criteria, not his proprietary scans.
    """
    rows = [b for b in bars if len(b) >= 6
            and all(isinstance(b[i], (int, float)) and b[i] == b[i] for i in (2, 3, 4, 5))]
    n = len(rows)
    if n < 60:
        return None
    h = [r[2] for r in rows]
    l = [r[3] for r in rows]
    c = [r[4] for r in rows]
    v = [r[5] if isinstance(r[5], (int, float)) and r[5] == r[5] else 0 for r in rows]
    px = px_live if (isinstance(px_live, (int, float)) and px_live > 0) else c[-1]

    w = min(252, n)
    hi52, lo52 = max(h[-w:]), min(l[-w:])
    adv20 = sum(v[-20:]) / min(20, n)
    adv_usd = adv20 * px
    base50 = sum(v[-51:-1]) / 50 if n >= 51 and sum(v[-51:-1]) > 0 else None
    volx = (v[-1] / base50) if base50 else None

    def gain(k):
        return (c[-1] / c[-k] - 1) * 100 if n >= k and c[-k] > 0 else None
    g10, g1m, g2m, g3m = gain(11), gain(22), gain(43), gain(64)

    trs = [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
           for i in range(max(1, n - 14), n)]
    atr_pct = (sum(trs) / len(trs)) / px * 100 if px > 0 else None

    if px < QULL_MIN_PX or adv_usd < QULL_MIN_LIQ:
        return None                     # base gates: tradable price + liquidity

    rng5 = (max(h[-5:]) / min(l[-5:]) - 1) * 100 if n >= 5 and min(l[-5:]) > 0 else None
    tt, tt_pass, setups = _qull_flags(
        px,
        sma20=_sma(c, 20), sma50=_sma(c, 50),
        sma200=_sma(c, 200), sma200p=_sma(c, 200, n - 10), sma20p=_sma(c, 20, n - 10),
        hi52=hi52, lo52=lo52, hi100=max(h[-100:]), rng5=rng5,
        lo10=min(l[-10:]), volx=volx, g10=g10, g2m=g2m)
    if not setups:
        return None
    return {
        "setups": setups, "tt": tt_pass,
        "ttMiss": [name for name, ok in tt if not ok][:2],
        "g1m": None if g1m is None else round(g1m, 1),
        "g3m": None if g3m is None else round(g3m, 1),
        "atrPct": None if atr_pct is None else round(atr_pct, 2),
        "advUsd": round(adv_usd),
        "offHi": round((px / hi52 - 1) * 100, 1) if hi52 > 0 else None,
        "volX": None if volx is None else round(volx, 2),
    }


def _para_metrics(bars, f):
    """Point-in-time ingredients for the parabolic score — computed for EVERY
    scanned name (setup match or not) so the whole universe can be ranked."""
    rows = [b for b in bars if len(b) >= 6
            and isinstance(b[4], (int, float)) and b[4] == b[4] and b[4] > 0]
    n = len(rows)
    if n < 6 or not f:
        return None
    h = [r[2] for r in rows]
    l = [r[3] for r in rows]
    c = [r[4] for r in rows]
    v = [r[5] if isinstance(r[5], (int, float)) and r[5] == r[5] else 0 for r in rows]
    px = c[-1]

    def g(k):
        return (px / c[-k] - 1) * 100 if n >= k and c[-k] > 0 else None

    base50 = sum(v[-51:-1]) / 50 if n >= 51 and sum(v[-51:-1]) > 0 else None
    trs = [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
           for i in range(max(1, n - 14), n)]
    atr = (sum(trs) / len(trs)) / px * 100 if px > 0 else None
    adv20 = sum(v[-20:]) / min(20, n)
    hi52 = max(h[-min(252, n):])
    return {
        "g5": g(6), "g1m": g(22), "g3m": g(64),
        "rng5": (max(h[-5:]) / min(l[-5:]) - 1) * 100
                if n >= 5 and min(l[-5:]) > 0 else None,
        "volx": (v[-1] / base50) if base50 else None,
        "atrPct": round(atr, 2) if atr else None,
        "offHi": round((px / hi52 - 1) * 100, 1) if hi52 > 0 else None,
        "advUsd": round(adv20 * px),
    }


def _rank(rows):
    """Percentile-rank each factor across the scanned set and blend a score.

    LOW VOL is inverted (low σ ⇒ high percentile — it is the low-vol anomaly,
    not a vol bet). VALUE is blended from per-component ranks: inverse P/E and
    dividend yield are each ranked only among the names that carry that datum
    (fundamentals exist solely for feed names), missing ⇒ neutral 50.
    """
    def pcts(key, invert=False):
        vals = [r["f"].get(key) for r in rows if r["f"].get(key) is not None]
        out = []
        for r in rows:
            v = r["f"].get(key)
            if v is None or not vals:
                out.append(None)
                continue
            p = _pct(v, vals)
            out.append(100 - p if invert else p)
        return out

    comp = {
        "mom": pcts("mom"),
        "trd": pcts("trd"),
        "low": pcts("annVol", invert=True),
        "vlq": pcts("vlq"),
        "hi": pcts("hi"),
    }
    comp["val"] = pcts("pe", invert=True)
    dyld = pcts("dy")
    for i in range(len(rows)):
        parts = [p for p in (comp["val"][i], dyld[i]) if p is not None]
        comp["val"][i] = sum(parts) / len(parts) if parts else None

    keys = list(WEIGHTS)
    for i, r in enumerate(rows):
        for k in keys:
            r[k] = comp[k][i]
        r["score"] = round(sum(w * (r[k] if r[k] is not None else 50)
                               for k, w in WEIGHTS.items()))
    rows.sort(key=lambda r: -r["score"])
    return rows


def _quintiles(rows):
    """Sort names by 12-1 momentum as of one month ago; average each quintile's
    return over the month since (the month momentum skips IS the forward window).

    In-sample and look-ahead by construction — it shows the model's internal
    consistency on this universe, never tradable performance.
    """
    pts = sorted((r["f"]["mom"], r["f"]["fwd"]) for r in rows
                 if r["f"].get("mom") is not None and r["f"].get("fwd") is not None)
    if len(pts) < 25:
        return None
    buckets = [[] for _ in range(5)]
    for i, (_, fwd) in enumerate(pts):
        buckets[min(4, i * 5 // len(pts))].append(fwd)
    return {"q": [round(sum(b) / len(b), 2) if b else None for b in buckets],
            "n": len(pts)}


def _publish(rows, done, total, failed):
    ranked = _rank(list(rows))
    prev = _STATE.get("prevRanks") or {}
    # rank history: d7 = rank change vs the newest snapshot at least ~5 days old
    now = time.time()
    hent = []
    try:
        hent = _hist().get(_STATE.get("market") or "") or []
    except Exception:
        hent = []
    out = []
    for i, r in enumerate(ranked[:TOP_N]):
        f = r["f"]
        pr = prev.get(r["sym"])
        d7, d7new = _d7_from(hent, now, r["sym"], i + 1)
        out.append({
            "sym": r["sym"], "disp": r["disp"], "name": r["name"],
            "kind": r["kind"], "sect": r["sect"], "score": r["score"],
            "onfeed": r["onfeed"], "dRank": (pr - (i + 1)) if pr is not None else None,
            "d7": d7, "d7new": d7new,
            "mom": r["mom"], "trd": r["trd"], "low": r["low"],
            "vlq": r["vlq"], "val": r["val"], "hi": r["hi"],
            "momRaw": None if f["mom"] is None else round(f["mom"], 1),
            "trdRaw": None if f["trd"] is None else round(f["trd"], 1),
            "vlqRaw": None if f["vlq"] is None else round(f["vlq"], 1),
            "hiRaw": None if f["hi"] is None else round(f["hi"], 1),
            "annVol": None if f["annVol"] is None else round(f["annVol"], 1),
            "advUsd": None if f["advUsd"] is None else round(f["advUsd"]),
            "pe": f["pe"], "dy": f["dy"],
            "px": r["px"], "chg": r["chg"], "pct": r["pct"], "dec": r["dec"],
        })
    # ---- parabolic score: percentile blend of the traits that precede the
    # 20-50%+ swings his setups hunt — setup tag, recent acceleration (5-day
    # gain), tightness (inverse 5-day range), volume expansion, 52-week
    # position, and ATR% (fast movers move). Deterministic given the data.
    pa_rows = [r for r in ranked if r.get("pa")]
    acc = [r["pa"]["g5"] for r in pa_rows]
    tgh = [r["pa"]["rng5"] for r in pa_rows]
    vxs = [r["pa"]["volx"] for r in pa_rows]
    his = [r["f"]["hi"] for r in pa_rows]
    ats = [r["pa"]["atrPct"] for r in pa_rows]
    for r in ranked:
        pa = r.get("pa")
        if not pa:
            r["pscore"] = None
            continue
        bonus = 25
        if r.get("q"):
            bonus = max(QULL_SETUP_BONUS.get(s, 25) for s in r["q"]["setups"])
        r["pscore"] = round(
            0.30 * bonus
            + 0.20 * _pct(pa["g5"], acc)
            + 0.15 * (100 - _pct(pa["rng5"], tgh))
            + 0.15 * _pct(pa["volx"], vxs)
            + 0.10 * _pct(r["f"]["hi"], his)
            + 0.10 * _pct(pa["atrPct"], ats))

    def _qrow(r):
        qd = r.get("q") or {}
        pa = r.get("pa") or {}
        return {
            "sym": r["sym"], "disp": r["disp"], "name": r["name"],
            "onfeed": r["onfeed"], "sect": r["sect"], "pscore": r.get("pscore"),
            "setups": qd.get("setups") or [], "tt": qd.get("tt", False),
            "ttMiss": qd.get("ttMiss") or [],
            "g1m": qd.get("g1m", pa.get("g1m")),
            "g3m": qd.get("g3m", pa.get("g3m")),
            "atrPct": qd.get("atrPct", pa.get("atrPct")),
            "advUsd": qd.get("advUsd", pa.get("advUsd")),
            "offHi": qd.get("offHi", pa.get("offHi")),
            "volX": qd.get("volX", pa.get("volx")),
            "px": r["px"], "chg": r["chg"], "pct": r["pct"], "dec": r["dec"],
        }

    qrows = [_qrow(r) for r in ranked if r.get("q")]
    qrows.sort(key=lambda x: (-len(x["setups"]),
                              x["g3m"] if x["g3m"] is not None else -1e9), reverse=True)
    para = sorted((_qrow(r) for r in ranked if r.get("pscore") is not None),
                  key=lambda x: -(x["pscore"] or 0))[:100]
    with _LOCK:
        _STATE.update(done=done, total=total, failed=failed, results=out,
                      quintiles=_quintiles(ranked), qull=qrows[:400], para=para)


def _scan(market):
    try:
        snap = screener_all.all_stocks(market)
        rows_raw = snap.get("rows") or []
        rows_raw = [r for r in rows_raw if r.get("px") and r["px"] > 0]
        # biggest dollar-volume names first: partial rankings are useful early
        rows_raw.sort(key=lambda r: -((r.get("volume") or 0) * r["px"]))
        with _LOCK:
            _STATE["total"] = len(rows_raw)
            _STATE["asof"] = snap.get("asof") or ""
        if not rows_raw:
            with _LOCK:
                _STATE.update(running=False, finished=time.time(),
                              error="screener feed returned no rows")
            return

        scanned, failed, attempts = [], 0, 0
        aborted = False
        import concurrent.futures as cf
        ex = cf.ThreadPoolExecutor(max_workers=POOL)
        try:
            futs = {ex.submit(_bars_for, r["symbol"]): r for r in rows_raw}
            for fut in cf.as_completed(futs):
                r = futs[fut]
                attempts += 1
                try:
                    bars = fut.result()
                except Exception:
                    bars = []
                if not bars:
                    failed += 1
                else:
                    disp = _feed_sym(r["symbol"])
                    q = md.quote(disp) if disp else None
                    pe = q.get("pe") if q else None
                    dy = q.get("dy") if q else None
                    f = _factors(bars, pe, dy)
                    if f:
                        last = bars[-1][4]
                        is_etf = (r.get("sector") or "").upper() == "ETF" or \
                                 (q is not None and q.get("sector") == "ETF")
                        qd = _qull(bars, (q or {}).get("px"))
                        scanned.append({
                            "sym": r["symbol"], "disp": disp,
                            "name": (q or {}).get("name") or r.get("name") or r["symbol"],
                            "kind": "ETF" if is_etf else "EQ",
                            "sect": (r.get("sector") or "").upper(),
                            "f": f, "q": qd, "pa": _para_metrics(bars, f),
                            "onfeed": bool(disp),
                            "px": (q or {}).get("px", last),
                            "chg": (q or {}).get("chg", r.get("chg")),
                            "pct": (q or {}).get("pct", r.get("pct")),
                            "dec": (q or {}).get("dec", 2),
                        })
                    else:
                        failed += 1
                if attempts <= 100 and failed > _ABORT_AFTER_FAILS:
                    with _LOCK:
                        _STATE["error"] = "upstream chart API failing — scan aborted, try RESCAN later"
                    aborted = True
                    break
                if time.time() - _STATE["started"] > BUDGET_S:
                    with _LOCK:
                        _STATE["error"] = "time budget reached — RESCAN continues from cache"
                    aborted = True
                    break
                if attempts % 25 == 0:
                    _publish(scanned, attempts, len(rows_raw), failed)
        finally:
            # a break must leave queued chart fetches un-run, not drain them all
            ex.shutdown(wait=False, cancel_futures=True)
        _publish(scanned, len(rows_raw) if not aborted else attempts,
                 len(rows_raw), failed)
        with _LOCK:
            _STATE.update(running=False, finished=time.time())
        st = state()
        if st["results"]:
            _save_snapshot(market, st)
            # today's ranks join the history AFTER the d7 fields were computed,
            # so the next scan measures itself against this snapshot
            _append_hist(market, st.get("finished") or time.time(),
                         {r["sym"]: i + 1 for i, r in enumerate(st["results"])})
            start_backtest()          # refresh the walk-forward over fresh caches
            start_qbt()               # and the Qullamaggie event study
    except Exception:                                        # never kill the server
        traceback.print_exc()
        with _LOCK:
            _STATE.update(running=False, finished=time.time(),
                          error="scan failed — see server log")


# ---------------------------------------------------------------------------
# walk-forward backtest — the price/volume factors over cached 2Y bars
# ---------------------------------------------------------------------------

_BT_PW = {"mom": 0.30, "trd": 0.20, "low": 0.10, "vlq": 0.10, "hi": 0.10}
_BT_TOT = sum(_BT_PW.values())          # value excluded: no point-in-time fundamentals
_BT_MIN_BARS = 390                      # ~2Y: a 252-bar look-back plus rebalances


def _collect_deep(min_bars=_BT_MIN_BARS):
    """Every cached name with deep enough bars → (dates, closes, vols, highs, lows)."""
    series = []
    if not _CACHE_DIR.exists():
        return series
    for p in _CACHE_DIR.glob("*.json"):
        try:
            d = json.loads(p.read_text())
        except Exception:
            continue
        if d.get("v") != 2:
            continue
        bars = d.get("bars") or []
        if len(bars) < min_bars:
            continue
        try:
            triple = sorted((b[0], float(b[4]), float(b[5] or 0), float(b[2]), float(b[3])) for b in bars)
            dates = [t[0] for t in triple]
            closes = [t[1] for t in triple]
            vols = [t[2] for t in triple]
            highs = [t[3] for t in triple]
            lows = [t[4] for t in triple]
        except (TypeError, ValueError, IndexError):
            continue
        if min(closes) <= 0:
            continue
        series.append((dates, closes, vols, highs, lows))
    return series


def _bt_core(series, step=21, top=10):
    """Walk-forward: at each monthly rebalance rank on the price/volume factors
    using ONLY data up to that day, hold the top-N equal-weight for a month.
    Benchmark: equal-weight average of every eligible name that month."""
    if not series:
        return {"error": "no cached bar history to test"}
    cal = max(series, key=lambda s: len(s[0]))[0]
    N = len(cal)
    if N < 252 + 2 * step:
        return {"error": "not enough deep bar history — RESCAN extends coverage"}
    M = len(series)
    px, vl = [], []
    for dates, closes, vols, _highs, _lows in series:
        p = [None] * N
        v = [0.0] * N
        j = -1
        for i, d in enumerate(cal):
            while j + 1 < len(dates) and dates[j + 1] <= d:
                j += 1
            if j >= 0:
                p[i], v[i] = closes[j], vols[j]
        px.append(p)
        vl.append(v)
    first = [next((i for i, x in enumerate(p) if x is not None), None) for p in px]

    curve, rets_m, rets_b, eligs = [], [], [], []
    eq_m = eq_b = 1.0
    for i in range(252, N - step, step):
        rows = []
        for k in range(M):
            fi = first[k]
            if fi is None or i - fi < 252 or px[k][i] is None or px[k][i + step] is None:
                continue
            c = px[k]
            p = c[i]
            mom = (c[i - 21] / c[i - 252] - 1) * 100 if c[i - 252] > 0 else None

            def sma(w, arr=c):
                seg = arr[i + 1 - w:i + 1]
                return sum(seg) / w if len(seg) == w and None not in seg else None
            s50, s200 = sma(50), sma(200)
            pts = of = 0
            if s50 is not None:
                of += 1
                pts += p > s50
            if s200 is not None:
                of += 1
                pts += p > s200
            if s50 is not None and s200 is not None:
                of += 1
                pts += s50 > s200
            of += 1
            pts += p > c[i - 21]
            trd = pts / of * 100

            seg = c[i - 125:i + 1]
            if len(seg) == 126 and None not in seg and all(x > 0 for x in seg):
                r = [seg[t] / seg[t - 1] - 1 for t in range(1, 126)]
                mu = sum(r) / 125
                vol = (sum((x - mu) ** 2 for x in r) / 125) ** 0.5 * math.sqrt(252) * 100
            else:
                vol = None
            if i >= 63:
                up = tot = 0.0
                for t in range(i - 62, i + 1):
                    tot += vl[k][t]
                    if c[t] >= c[t - 1]:
                        up += vl[k][t]
                vlq = up / tot * 100 if tot else None
            else:
                vlq = None
            w = c[i - 251:i + 1]
            if len(w) == 252 and None not in w:
                hi52, lo52 = max(w), min(w)
                hi = (p - lo52) / (hi52 - lo52) * 100 if hi52 > lo52 else None
            else:
                hi = None
            rows.append((k, {"mom": mom, "trd": trd, "low": vol, "vlq": vlq, "hi": hi}))
        if len(rows) < top + 1:
            continue

        def pct(v, vals):
            fin = [x for x in vals if x is not None]
            if v is None or not fin:
                return 50.0
            return sum(1 for x in fin if x < v) / len(fin) * 100.0

        raws = {nm: [f[nm] for _, f in rows] for nm in _BT_PW}
        scored = sorted(
            (sum(_BT_PW[nm] / _BT_TOT *
                 ((100 - pct(f[nm], raws[nm])) if nm == "low" else pct(f[nm], raws[nm]))
                 for nm in _BT_PW), k) for k, f in rows)
        pick = [k for _, k in scored[-top:]]     # descending: top scores, not bottom
        fw = [(px[k][i + step] / px[k][i] - 1) for k in pick]
        ba = [(px[k][i + step] / px[k][i] - 1) for k, _ in rows]
        r_m, r_b = sum(fw) / len(fw), sum(ba) / len(ba)
        eq_m *= 1 + r_m
        eq_b *= 1 + r_b
        rets_m.append(r_m)
        rets_b.append(r_b)
        eligs.append(len(rows))
        curve.append({"t": cal[i], "m": round(eq_m * 100, 2), "b": round(eq_b * 100, 2)})
    if not curve:
        return {"error": "no complete rebalances yet — deep caches still filling (RESCAN extends them)"}

    def stats(rets):
        n = len(rets)
        mu = sum(rets) / n
        sd = (sum((x - mu) ** 2 for x in rets) / n) ** 0.5 if n > 1 else 0.0
        e = peak = 1.0
        dd = 0.0
        for r in rets:
            e *= 1 + r
            peak = max(peak, e)
            dd = min(dd, e / peak - 1)
        return {"ann": round(mu * 12 * 100, 1),
                "sharpe": round(mu / sd * (12 ** 0.5), 2) if sd else None,
                "maxdd": round(dd * 100, 1)}

    return {
        "n": len(curve), "coverage": M,
        "avgElig": round(sum(eligs) / len(eligs)),
        "curve": curve,
        "stats": {
            "model": stats(rets_m), "bench": stats(rets_b),
            "totalM": round((eq_m - 1) * 100, 1), "totalB": round((eq_b - 1) * 100, 1),
            "hit": round(sum(1 for a, b in zip(rets_m, rets_b) if a >= b) / len(curve) * 100),
        },
        "note": "WALK-FORWARD · MONTHLY REBALANCE · TOP-10 EQUAL-WEIGHT VS EQUAL-WEIGHT UNIVERSE · "
                "PRICE/VOLUME FACTORS ONLY (80% OF MODEL WEIGHT — VALUE HAS NO POINT-IN-TIME FUNDAMENTALS) · "
                "UNIVERSE = TODAY'S LISTINGS (SURVIVORSHIP BIAS INFLATES EVERYTHING) · NAMES WITH ≥2Y OF CACHED BARS ONLY",
    }


def start_backtest():
    """Compute the walk-forward off the disk caches in a daemon thread."""
    with _LOCK:
        bt = _STATE.get("backtest") or {}
        if bt.get("running"):
            return state()
        _STATE["backtest"] = {"running": True, "error": None}

    def go():
        try:
            res = _bt_core(_collect_deep())
        except Exception as e:                       # never kill the server
            traceback.print_exc()
            res = {"error": "backtest failed — see server log"}
        with _LOCK:
            res["running"] = False
            res["finished"] = time.time()
            _STATE["backtest"] = res
        if "error" not in res:
            try:
                with _FILE_LOCK:                 # merge into the LATEST file state
                    snaps = _snapshots()
                    mk = _STATE.get("market")
                    if mk and isinstance(snaps.get(mk), dict):
                        snaps[mk]["backtest"] = res
                        _atomic_write_json(_LAST_FILE, snaps)
            except Exception:
                pass                                 # persistence is best-effort

    threading.Thread(target=go, daemon=True).start()
    return state()


# ---------------------------------------------------------------------------
# Qullamaggie event study — every historical day a setup matched, what happened
# next? Measured forward 5/10/21 sessions vs the same-day equal-weight universe.
# ---------------------------------------------------------------------------

def _roll_max(arr, w):
    out = [None] * len(arr)
    dq = deque()
    for i, x in enumerate(arr):
        while dq and arr[dq[-1]] <= x:
            dq.pop()
        dq.append(i)
        while dq[0] <= i - w:
            dq.popleft()
        out[i] = arr[dq[0]]          # <w days in: max of everything so far (parity with live slices)
    return out


def _roll_min(arr, w):
    out = [None] * len(arr)
    dq = deque()
    for i, x in enumerate(arr):
        while dq and arr[dq[-1]] >= x:
            dq.pop()
        dq.append(i)
        while dq[0] <= i - w:
            dq.popleft()
        out[i] = arr[dq[0]]
    return out


_QBT_MIN_BARS = 140            # BURST needs ~a month; template setups need 200+


def _qull_bt_run(series, fwd_windows=(5, 10, 21)):
    """Event study over the shared classifier: align every deep-cache name on
    one calendar, walk day by day, and wherever _qull_flags fired record the
    forward returns. Baseline: the same-day equal-weight mean of every name
    passing the same price/liquidity gates."""
    if not series:
        return {"error": "no cached bar history to test"}
    cal = max(series, key=lambda s: len(s[0]))[0]
    N = len(cal)
    if N < 90:
        return {"error": "not enough deep bar history — RESCAN extends coverage"}
    M = len(series)
    CH, CL, CC, CV = [], [], [], []
    first = []
    for dates, closes, vols, highs, lows in series:
        fh = [None] * N
        fl = [None] * N
        fc = [None] * N
        fv = [0.0] * N
        j = -1
        for i, d in enumerate(cal):
            while j + 1 < len(dates) and dates[j + 1] <= d:
                j += 1
            if j >= 0:
                fh[i], fl[i], fc[i], fv[i] = highs[j], lows[j], closes[j], vols[j]
        CH.append(fh)
        CL.append(fl)
        CC.append(fc)
        CV.append(fv)
        first.append(next((i for i, x in enumerate(fc) if x is not None), None))

    # rolling highs/lows per name (monotonic deques, O(1) amortized per day);
    # rolled from the name's first real bar — the pre-listing None padding
    # would poison the comparisons
    R = []
    for k in range(M):
        f0 = first[k] or 0
        seg_h = CH[k][f0:]
        seg_l = CL[k][f0:]
        pad = [None] * f0
        R.append([
            pad + _roll_max(seg_h, 252), pad + _roll_min(seg_l, 252),
            pad + _roll_max(seg_h, 100), pad + _roll_max(seg_h, 5),
            pad + _roll_min(seg_l, 5), pad + _roll_min(seg_l, 10),
        ])
    # prefix sums: closes (SMA), volume, up-volume, true range
    PC, PV, PU, PT = [], [], [], []
    for k in range(M):
        c, h, l, v = CC[k], CH[k], CL[k], CV[k]
        pc = [0.0] * (N + 1)
        pv = [0.0] * (N + 1)
        pu = [0.0] * (N + 1)
        pt = [0.0] * (N + 1)
        for i in range(N):
            pc[i + 1] = pc[i] + (c[i] or 0)
            pv[i + 1] = pv[i] + (v[i] or 0)
            up = (v[i] or 0) if (i and c[i] is not None and c[i - 1] is not None
                                 and c[i] >= c[i - 1]) else 0.0
            pu[i + 1] = pu[i] + up
            tr = 0.0
            if i and c[i] is not None and c[i - 1] is not None:
                tr = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
            pt[i + 1] = pt[i] + tr
        PC.append(pc)
        PV.append(pv)
        PU.append(pu)
        PT.append(pt)

    # pass A — per-calendar-day equal-weight baselines (same gates as signals)
    B = {w: [0.0] * N for w in fwd_windows}
    C = {w: [0] * N for w in fwd_windows}
    PB21 = [0.0] * N                  # +25%-in-21d count (the "parabolic" bar)
    for k in range(M):
        f0 = first[k]
        if f0 is None:
            continue
        c = CC[k]
        for t in range(max(f0, 1), N):
            px = c[t]
            if px is None or px < QULL_MIN_PX:
                continue
            adv20 = (PV[k][t + 1] - PV[k][max(0, t + 1 - 20)]) / max(1, min(20, t + 1))
            if adv20 * px < QULL_MIN_LIQ:
                continue
            for w in fwd_windows:
                if t + w < N and c[t + w] is not None:
                    r = c[t + w] / px - 1
                    B[w][t] += r
                    C[w][t] += 1
                    if w == 21 and r >= 0.25:
                        PB21[t] += 1

    # pass B — signals
    agg = {}

    def bucket(s):
        return agg.setdefault(s, {"n": 0, "fw5": [], "fw10": [], "fw21": [],
                                  "b10": [], "pb21": []})

    for k in range(M):
        f0 = first[k]
        if f0 is None:
            continue
        c = CC[k]
        Rk = R[k]
        for t in range(max(f0, 62), N - 1):
            px = c[t]
            if px is None or px < QULL_MIN_PX:
                continue
            adv20 = (PV[k][t + 1] - PV[k][max(0, t + 1 - 20)]) / max(1, min(20, t + 1))
            if adv20 * px < QULL_MIN_LIQ:
                continue
            hist = t - f0 + 1
            sma20 = (PC[k][t + 1] - PC[k][t + 1 - 20]) / 20 if hist >= 20 else None
            sma50 = (PC[k][t + 1] - PC[k][t + 1 - 50]) / 50 if hist >= 50 else None
            sma200 = (PC[k][t + 1] - PC[k][t + 1 - 200]) / 200 if hist >= 200 else None
            sma200p = (PC[k][t - 9] - PC[k][t - 9 - 200]) / 200 if hist - 10 >= 200 else None
            sma20p = (PC[k][t - 9] - PC[k][t - 9 - 20]) / 20 if hist - 10 >= 20 else None
            base50 = (PV[k][t] - PV[k][t - 50]) / 50 if hist - 1 >= 50 else None
            volx = (CV[k][t] / base50) if base50 else None
            g10 = (c[t] / c[t - 10] - 1) * 100 if hist >= 11 and c[t - 10] > 0 else None
            g2m = (c[t] / c[t - 42] - 1) * 100 if hist >= 43 and c[t - 42] > 0 else None
            rng5 = (Rk[3][t] / Rk[4][t] - 1) * 100 if Rk[4][t] else None
            _tt, _ttp, setups = _qull_flags(
                px, sma20, sma50, sma200, sma200p, sma20p,
                hi52=Rk[0][t], lo52=Rk[1][t], hi100=Rk[2][t], rng5=rng5,
                lo10=Rk[5][t], volx=volx, g10=g10, g2m=g2m)
            if not setups:
                continue
            fwd = {}
            for w in fwd_windows:
                if t + w < N and c[t + w] is not None and C[w][t]:
                    fwd[w] = (c[t + w] / px - 1, B[w][t] / C[w][t])
            f21 = fwd.get(21)
            for s in setups:
                a = bucket(s)
                a["n"] += 1
                if fwd.get(5):
                    a["fw5"].append(fwd[5][0])
                if fwd.get(10):
                    a["fw10"].append(fwd[10][0])
                    a["b10"].append(fwd[10][1])
                if f21:
                    a["fw21"].append(f21[0])
                    a["pb21"].append(PB21[t] / C[21][t] if C[21][t] else None)
            if f21:                                   # pooled "ANY" bucket
                a = bucket("ANY")
                a["n"] += 1
                if fwd.get(5):
                    a["fw5"].append(fwd[5][0])
                if fwd.get(10):
                    a["fw10"].append(fwd[10][0])
                    a["b10"].append(fwd[10][1])
                a["fw21"].append(f21[0])
                a["pb21"].append(PB21[t] / C[21][t] if C[21][t] else None)

    def stats_from(a):
        # each window reports over its own non-empty subset — a signal near the
        # series end has no 21d forward yet and must not be silently dropped
        if not a["n"] or not (a["fw5"] or a["fw10"] or a["fw21"]):
            return None

        def m(xs):
            return round(sum(xs) / len(xs) * 100, 2) if xs else None

        def med(xs):
            if not xs:
                return None
            s = sorted(xs)
            return round(s[len(s) // 2] * 100, 2)

        win10 = round(sum(1 for x in a["fw10"] if x > 0) / len(a["fw10"]) * 100, 1) \
            if a["fw10"] else None
        avg10 = m(a["fw10"])
        base10 = m(a["b10"])
        pb = [x for x in a["pb21"] if x is not None]
        return {
            "n": a["n"],
            "win10": win10,
            "avg5": m(a["fw5"]),
            "avg10": avg10,
            "avg21": m(a["fw21"]),
            "med21": med(a["fw21"]),
            "base10": base10,
            "edge10": round(avg10 - base10, 2)
                      if avg10 is not None and base10 is not None else None,
            "para21": round(sum(1 for x in a["fw21"] if x >= 0.25) / len(a["fw21"]) * 100, 1)
                      if a["fw21"] else None,
            "basePara21": round(m(pb), 1) if pb else None,
        }

    setups_out = {s: st for s, a in sorted(agg.items()) if (st := stats_from(a))}
    return {
        "coverage": M, "days": N, "span": [cal[0], cal[-1]],
        "setups": setups_out,
        "note": "EVENT STUDY — EVERY HISTORICAL DAY A SETUP MATCHED, FORWARD RETURNS MEASURED 5/10/21 SESSIONS LATER "
                "VS THE SAME-DAY EQUAL-WEIGHT UNIVERSE (SAME PRICE/LIQUIDITY GATES). PARA21 = SHARE OF SIGNALS UP ≥25% "
                "IN 21 SESSIONS (THE 20-50%+ SWING BAR). SURVIVORSHIP BIAS: TODAY'S LISTINGS ONLY. PAST HIT RATES DO NOT "
                "GUARANTEE FUTURE ONES — EDUCATIONAL RESEARCH, NOT INVESTMENT ADVICE.",
    }


def start_qbt():
    """Compute the Qullamaggie event study off the disk caches (single-flight)."""
    with _LOCK:
        bt = _STATE.get("qbt") or {}
        if bt.get("running"):
            return state()
        _STATE["qbt"] = {"running": True, "error": None}

    def go():
        try:
            res = _qull_bt_run(_collect_deep(_QBT_MIN_BARS))
        except Exception as e:                       # never kill the server
            traceback.print_exc()
            res = {"error": "qull backtest failed — see server log"}
        with _LOCK:
            res["running"] = False
            res["finished"] = time.time()
            _STATE["qbt"] = res
        if "error" not in res:
            try:
                with _FILE_LOCK:                 # merge into the LATEST file state
                    snaps = _snapshots()
                    mk = _STATE.get("market")
                    if mk and isinstance(snaps.get(mk), dict):
                        snaps[mk]["qbt"] = res
                        _atomic_write_json(_LAST_FILE, snaps)
            except Exception:
                pass                                 # persistence is best-effort

    threading.Thread(target=go, daemon=True).start()
    return state()


# ---------------------------------------------------------------------------
# nightly auto-refresh — bars are daily, so one pass after the US close keeps
# the ranking, the Qullamaggie scanner and the backtests honest every morning
# ---------------------------------------------------------------------------

def _next_refresh_ts():
    try:
        from datetime import datetime, timedelta, timezone
        try:
            from zoneinfo import ZoneInfo
            et = ZoneInfo("America/New_York")
        except Exception:
            et = timezone(timedelta(hours=-5))
        now = datetime.now(et)
        for add in range(0, 8):
            d = (now + timedelta(days=add)).date()
            if d.weekday() >= 5:
                continue
            cand = datetime(d.year, d.month, d.day, 17, 30, tzinfo=et)
            if cand > now:
                return cand.timestamp()
    except Exception:
        pass
    return time.time() + 6 * 3600


def start_autorefresh():
    """Called once from the real server entry point (never from tests)."""
    if _AUTO["enabled"]:
        return
    _AUTO["enabled"] = True
    _AUTO["next"] = _next_refresh_ts()

    def loop():
        while _AUTO["enabled"]:
            while _AUTO["enabled"] and time.time() < _AUTO["next"]:
                time.sleep(min(60, max(1, _AUTO["next"] - time.time())))
            if not _AUTO["enabled"]:
                return
            try:
                markets = [k for k, v in _snapshots().items() if isinstance(v, dict)] or ["nasdaq"]
                for mk in markets:
                    if not _STATE["running"]:
                        start(mk)
            except Exception:
                pass
            _AUTO["next"] = _next_refresh_ts()

    threading.Thread(target=loop, daemon=True).start()


# ---------------------------------------------------------------------------
# persistence — the finished ranking survives server restarts
# ---------------------------------------------------------------------------

def _atomic_write_json(path, obj):
    """Write-then-replace: a concurrent reader must never see a half-file."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(obj))
        tmp.replace(path)
    except Exception:
        pass  # persistence is best-effort


def _snapshots():
    try:
        d = json.loads(_LAST_FILE.read_text())
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _hist():
    """Rank history: market -> [{t, ranks:{sym: rank}}], oldest first, capped."""
    try:
        d = json.loads(_HIST_FILE.read_text())
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _append_hist(market, finished, ranks):
    try:
        with _FILE_LOCK:
            h = _hist()
            arr = h.get(market) or []
            arr.append({"t": finished, "ranks": ranks})
            h[market] = arr[-40:]            # ~40 scan days is plenty for trend lines
            _atomic_write_json(_HIST_FILE, h)
    except Exception:
        pass  # persistence is best-effort


def _d7_from(entries, now, sym, cur_rank):
    """(rank change vs the newest entry ≥5 days old, is_new_to_list) — pure."""
    past = None
    for e in entries:
        if not isinstance(e, dict):
            continue
        if now - (e.get("t") or 0) >= 5 * 86400:
            past = e
        else:
            break
    if not past:
        return None, False
    pr = (past.get("ranks") or {}).get(sym)
    if pr is None:
        return None, True
    return pr - cur_rank, False


def _save_snapshot(market, st):
    try:
        with _FILE_LOCK:
            snaps = _snapshots()
            snaps[market] = {
                "market": market,
                "asof": st.get("asof") or "",
                "finished": st.get("finished") or time.time(),
                "quintiles": st.get("quintiles"),
                "results": st.get("results") or [],
                "qull": st.get("qull") or [],
                "para": st.get("para") or [],
                "ranks": {r["sym"]: i + 1 for i, r in enumerate(st.get("results") or [])},
            }
            _atomic_write_json(_LAST_FILE, snaps)
    except Exception:
        pass  # persistence is best-effort


def _hydrate():
    """Reload the most recent completed scan so a restart keeps its ranking."""
    try:
        blocks = [s for s in _snapshots().values()
                  if isinstance(s, dict) and s.get("results")]
        if not blocks:
            return
        newest = max(blocks, key=lambda s: s.get("finished") or 0)
        with _LOCK:
            _STATE.update(market=newest.get("market"),
                          asof=newest.get("asof") or "",
                          finished=newest.get("finished") or 0.0,
                          results=list(newest.get("results") or []),
                          qull=list(newest.get("qull") or []),
                          para=list(newest.get("para") or []),
                          quintiles=newest.get("quintiles"),
                          backtest=newest.get("backtest"),
                          qbt=newest.get("qbt"),
                          total=len(newest.get("results") or []),
                          prevRanks=dict(newest.get("ranks") or {}))
    except Exception:
        pass


_hydrate()

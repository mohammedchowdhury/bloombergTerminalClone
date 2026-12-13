#!/usr/bin/env python3
"""
Bloomberg Terminal clone — zero-dependency server.

Serves the web client, a REST API and a Server-Sent-Events stream that pushes
market ticks and breaking news. Run:  python3 server/app.py  →  localhost:8337
Env: PORT=8337  BLOOM_DATA=auto|live|sim
"""

import json
import math
import os
import queue
import random
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs, unquote

SERVER_DIR = Path(__file__).resolve().parent
ROOT = SERVER_DIR.parent
WEB = ROOT / "web"
sys.path.insert(0, str(SERVER_DIR))

import market_data as md      # noqa: E402
import news as newsfeed       # noqa: E402
import live as livewire       # noqa: E402
import prefs as prefstore     # noqa: E402
import eco as econ            # noqa: E402
import options as optmo       # noqa: E402
import bonds as bondos        # noqa: E402
import desk as deskmod        # noqa: E402

PORT = int(os.environ.get("PORT", "8337"))
MODE = os.environ.get("BLOOM_DATA", "live").lower()
LIVE_ONLY = MODE == "live"          # strict: never show simulated prices
# While bound to loopback the Host header is the only thing separating a real
# local request from a DNS-rebinding probe (a rebound name re-enters same-origin
# and defeats the same-origin policy). Refuse foreign Hosts outright.
STRICT_HOST = os.environ.get("HOST", "127.0.0.1") in ("127.0.0.1", "localhost", "::1")
md.LIVE_ONLY = LIVE_ONLY
md.DATA_MODE = MODE

VERSION = "1.0.0"
START = time.time()
TICKS = [0]
REQUESTS = [0]
ALERTS_FIRED = [0]
LAST_POLL = {"hit": 0, "ts": 0.0}
_TAPE_CACHE = {}
_BOOK_CACHE = {}

MIME = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
        ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8",
        ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png",
        ".ico": "image/x-icon", ".woff2": "font/woff2", ".txt": "text/plain",
        ".webmanifest": "application/manifest+json"}


# ---------------------------------------------------------------------------
# SSE hub
# ---------------------------------------------------------------------------

class Client:
    def __init__(self, symbols):
        self.q = queue.Queue(maxsize=2000)
        self.symbols = set(symbols)
        self.alive = True


HUB_LOCK = threading.Lock()
CLIENTS = []


def register(symbols):
    c = Client(symbols)
    with HUB_LOCK:
        CLIENTS.append(c)
    return c


def unregister(c):
    c.alive = False
    with HUB_LOCK:
        if c in CLIENTS:
            CLIENTS.remove(c)


def watched_union():
    with HUB_LOCK:
        u = set()
        for c in CLIENTS:
            u |= c.symbols
        return u


def broadcast_ticks():
    quotes = []
    for sym in watched_union():
        q = md.quote(sym)
        if q:
            quotes.append(q)
    if not quotes:
        return
    with HUB_LOCK:
        clients = list(CLIENTS)
    for c in clients:
        subset = [q for q in quotes if q["symbol"] in c.symbols]
        if not subset:
            continue
        try:
            c.q.put_nowait(json.dumps({"type": "tick", "quotes": subset}))
        except queue.Full:
            unregister(c)


def _cache_put(cache, key, value, cap=100):
    """Bounded cache insert: drop the oldest entry once at cap. Keys are
    client-supplied symbols, so the dict must never grow with them."""
    if len(cache) >= cap and key not in cache:
        oldest = next(iter(cache))
        cache.pop(oldest, None)
    cache[key] = value


def broadcast_news(item):
    payload = json.dumps({"type": "news", "item": item})
    with HUB_LOCK:
        clients = list(CLIENTS)
    for c in clients:
        try:
            c.q.put_nowait(payload)
        except queue.Full:
            unregister(c)


def broadcast_all(payload):
    """Raw JSON payload to every connected client (alerts, ...)."""
    with HUB_LOCK:
        clients = list(CLIENTS)
    for c in clients:
        try:
            c.q.put_nowait(payload)
        except queue.Full:
            unregister(c)


# ---------------------------------------------------------------------------
# Price alerts (checked every tick, persisted server-side)
# ---------------------------------------------------------------------------

ALERTS = [a for a in (prefstore.get("alerts") or []) if isinstance(a, dict)]


def save_alerts():
    try:
        prefstore.set("alerts", ALERTS)
    except Exception:
        pass        # persistence is best-effort; the alert still fired in-memory


def check_alerts():
    fired = []
    for a in list(ALERTS):
        if a.get("triggered"):
            continue
        px, op = a.get("px"), a.get("op")
        if px is None or op not in (">", "<", "%"):
            continue                       # corrupt/legacy alert: skip, never crash the tick loop
        q = md.quote(a.get("symbol", ""))
        if not q:
            continue
        a["last"] = q["px"]
        hit = False
        if op == ">" and q["px"] > px:
            hit = True
        if op == "<" and q["px"] < px:
            hit = True
        if op == "%" and a.get("ref"):
            hit = abs(q["px"] / a["ref"] - 1) * 100 >= px
        if hit:
            a["triggered"] = int(time.time())
            fired.append(a)
    if fired:
        ALERTS_FIRED[0] += len(fired)
        save_alerts()
        for a in fired:
            broadcast_all(json.dumps({"type": "alert", "alert": a}))


# ---------------------------------------------------------------------------
# Background loops
# ---------------------------------------------------------------------------

def tick_loop():
    while True:
        try:
            md.tick()
            TICKS[0] += 1
            broadcast_ticks()
            check_alerts()
        except Exception as e:
            print("tick loop error:", e, file=sys.stderr)
        time.sleep(1.0)


def live_loop():
    """Poll real quotes (CNBC/Frankfurter/Coinbase) for the whole universe."""
    first = True
    while True:
        try:
            hit = livewire.poll()
            LAST_POLL["hit"] = hit or 0
            LAST_POLL["ts"] = time.time()
        except Exception as e:
            print("live loop error:", e, file=sys.stderr)
        if first:
            print("live data: first poll done", file=sys.stderr)
            first = False
        time.sleep(25)


def news_loop():
    rng = random.Random()
    while True:
        try:
            item = newsfeed.poll_new(rng)
            if item:
                broadcast_news(item)
        except Exception as e:
            print("news loop error:", e, file=sys.stderr)
        time.sleep(rng.uniform(25, 55))


def eco_loop():
    """Watch the economic calendar; on a release, burst sim vol + print a headline."""
    while True:
        try:
            for ev in econ.update():
                md.set_burst(2.5, 240)
                item = newsfeed.make_item(cat="MACRO")
                item["headline"] = f"JUST OUT: {ev['name']} {ev['actual']}{ev['unit']} vs {ev['survey']}{ev['unit']} est"
                item["body"] = (f"{ev['name']} printed {ev['actual']}{ev['unit']} versus a "
                                f"{ev['survey']}{ev['unit']} consensus (previous {ev['previous']}{ev['unit']}). "
                                f"Sim volatility is elevated for the next few minutes as desks reprice the path.\n\n"
                                f"The story is developing. Refresh for updates.")
                broadcast_news(item)
        except Exception as e:
            print("eco loop error:", e, file=sys.stderr)
        time.sleep(15)


# ---------------------------------------------------------------------------
# HTTP handler
# ---------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "BloomClone/" + VERSION

    def log_message(self, *a):
        pass

    # -- helpers ----------------------------------------------------------
    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _static(self, path):
        rel = unquote(path).lstrip("/") or "index.html"
        f = (WEB / rel).resolve()
        # containment must include the separator: ".../web" is also a string
        # prefix of a sibling ".../webfoo", which would leak files
        web_root = str(WEB.resolve())
        if not (f == WEB.resolve() or str(f).startswith(web_root + os.sep)):
            self.send_error(403)
            return
        if f.is_dir():
            f = f / "index.html"
        if not f.is_file():
            self.send_error(404, "Not found")
            return
        ext = f.suffix.lower()
        body = f.read_bytes()
        if ext in (".html", ".htm"):
            # cache-bust script/css URLs with the newest asset mtime — after the
            # no-cache-without-validator era, browsers can hold stale JS entries
            # forever; a changing query string makes every reload fresh
            import re as _re
            html = body.decode("utf-8", errors="replace")
            html = _re.sub(r'((?:src|href)="(?:js|css)/[^"?]+)("?)(?!\?v=)',
                           lambda m: f'{m.group(1)}?v={_asset_stamp()}{m.group(2)}', html)
            body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        # no-store: without a validator (ETag/Last-Modified) the browser cannot
        # revalidate a "no-cache" copy and keeps serving stale JS after fixes
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    # -- API ---------------------------------------------------------------
    def _api(self, path, qs):
        REQUESTS[0] += 1
        if path == "/api/resolve":
            out = md.resolve(qs.get("q", [""])[0])
            self._json({"query": qs.get("q", [""])[0], "matches": out})

        elif path == "/api/quotes":
            raw_syms = qs.get("symbols", [""])[0].split(",")
            syms = [s for s in (t.strip() for t in raw_syms) if s][:400]
            with_desc = qs.get("desc", ["0"])[0] == "1"
            out = []
            for s in syms:
                if s not in md.UNIVERSE and len(s.split()[0]) == 6 and s.endswith("Curncy"):
                    parts = s.split()[0]
                    if parts[:3] != parts[3:]:          # no USDUSD-style pseudo-crosses
                        md.ensure_cross(parts[:3], parts[3:])
                q = md.quote(s, with_desc=with_desc)
                if q:
                    out.append(q)
            self._json({"quotes": out, "ts": int(time.time())})

        elif path == "/api/history":
            sym = qs.get("symbol", [""])[0]
            rng = qs.get("range", ["1Y"])[0].upper()
            if rng not in ("1D", "5D", "1M", "3M", "6M", "1Y", "2Y", "5Y"):
                rng = "1Y"                       # never echo unknown range strings back
            if sym not in md.UNIVERSE:
                self._json({"error": "unknown symbol"}, 404)
                return
            self._json(md.history(sym, rng))

        elif path == "/api/most":
            with md._lock:
                eqs = [s for s, i in md.UNIVERSE.items()
                       if i.kind == "eq" and i.sector != "ETF"]
                quotes = [md.quote(s) for s in eqs]
                quotes = [q for q in quotes if q]
                if LIVE_ONLY:
                    quotes = [q for q in quotes if q["source"] in ("live", "calc")]
            quotes.sort(key=lambda q: -q["volume"])
            self._json({"quotes": quotes[:30]})

        elif path == "/api/news":
            sym = qs.get("symbol", [None])[0] or None
            if LIVE_ONLY:
                # REAL headlines from free RSS feeds (CNBC wire / Google News).
                # Tag items so the client's per-symbol filter keeps them: real
                # RSS carries no symbols/categories of its own.
                items = livewire.real_news(sym)
                if sym:
                    for it in items:
                        it.setdefault("symbols", [sym])
                for it in items:
                    it.setdefault("category", "NEWS")
                self._json({"items": items,
                            "note": "REAL NEWS — LIVE RSS FEEDS (CNBC · GOOGLE NEWS)",
                            "source": "live"})
                return
            try:
                limit = int(qs.get("limit", ["80"])[0])
            except ValueError:
                limit = 80
            limit = max(1, min(limit, 200))
            self._json({"items": newsfeed.latest(limit, sym)})

        elif path == "/api/news_search":
            q = (qs.get("q", [""])[0] or "").strip()[:80]
            if not q:
                self._json({"items": []})
                return
            self._json({"items": livewire.real_news(query=q), "source": "live"})

        elif path == "/api/trades":
            sym = qs.get("symbol", [""])[0]
            cached = _TAPE_CACHE.get(sym)
            if cached and time.time() - cached[0] < 5:
                self._json({"trades": cached[1], "source": "live"})
                return
            t = livewire.real_tape(sym)
            if t is None:
                self._json({"sim": True, "trades": []}, 200)
                return
            _cache_put(_TAPE_CACHE, sym, (time.time(), t))
            self._json({"trades": t, "source": "live"})

        elif path == "/api/book":
            sym = qs.get("symbol", [""])[0]
            cached = _BOOK_CACHE.get(sym)
            if cached and time.time() - cached[0] < 3:
                self._json({"book": cached[1], "source": "live"})
                return
            b = livewire.real_book(sym)
            if b is None:
                self._json({"sim": True, "book": None}, 200)
                return
            _cache_put(_BOOK_CACHE, sym, (time.time(), b))
            self._json({"book": b, "source": "live"})

        elif path == "/api/status":
            st = md.status()
            st.update({"uptime": int(time.time() - START), "version": VERSION,
                       "news": len(newsfeed.latest(1000)), "clients": len(CLIENTS),
                       "session": md.session_info(), "live_only": LIVE_ONLY})
            self._json(st)

        elif path == "/api/screen":
            kind = qs.get("kind", [None])[0]
            rows = []
            for sym in md.UNIVERSE:
                q = md.quote(sym)
                if not q:
                    continue
                if LIVE_ONLY and q["source"] not in ("live", "calc"):
                    continue
                if kind and q["kind"] != kind:
                    continue
                rows.append({k: q[k] for k in ("symbol", "name", "kind", "sector", "ccy",
                                               "px", "pct", "high", "low", "cap", "pe", "volume", "dy")})
            self._json({"rows": rows})

        elif path == "/api/eco":
            if LIVE_ONLY:
                self._json({"events": [], "burst": False, "disabled": True,
                            "note": "SIMULATED ECONOMIC CALENDAR DISABLED — LIVE-ONLY MODE"})
                return
            self._json({"events": econ.schedule(), "burst": md._burst() > 1.0})

        elif path == "/api/mtge":
            self._json(deskmod.mbs_ladder())

        elif path == "/api/wirp":
            self._json(deskmod.wirp(live_only=LIVE_ONLY))

        elif path == "/api/whales":
            import whales as _whales
            if qs.get("view", [None])[0] == "overlap":
                self._json(_whales.overlap_snapshot())
                return
            fund = qs.get("fund", [None])[0]
            if fund:
                prof = _whales.profile(fund)
                if not prof:
                    self._json({"error": f"unknown whale fund: {fund}"}, 404)
                    return
                self._json(prof)
            else:
                self._json(_whales.funds())

        elif path == "/api/congress":
            import congress as _congress
            if qs.get("view", [None])[0] == "top":
                try:
                    days = int(qs.get("days", ["90"])[0])
                except ValueError:
                    days = 90
                self._json(_congress.top(days=max(1, min(days, 730))))
                return
            who = qs.get("who", [None])[0]
            self._json(_congress.snapshot(who=who))

        elif path == "/api/insiders":
            import insiders as _insiders
            self._json(_insiders.snapshot())

        elif path == "/api/calendar":
            import corp_cal as _calmod
            kind = qs.get("kind", ["earnings"])[0]
            try:
                days = int(qs.get("days", ["7"])[0] or 7)
            except ValueError:
                days = 7
            self._json(_calmod.calendar(kind=kind, days=days))

        elif path == "/api/movers":
            movers = []
            for sym in md.UNIVERSE:
                q = md.quote(sym)
                if not q or q.get("kind") != "eq":
                    continue
                if LIVE_ONLY and q.get("source") not in ("live", "calc"):
                    continue
                movers.append({k: q.get(k) for k in ("symbol", "name", "px", "chg", "pct", "volume")})
            movers.sort(key=lambda m: -(m["pct"] or 0))
            up = [m for m in movers if (m["pct"] or 0) > 0][:10]
            down = [m for m in reversed(movers) if (m["pct"] or 0) < 0][:10]
            symbols = [sym for sym, ins in md.UNIVERSE.items() if ins.kind != "bond"]
            self._json({"up": up, "down": down, "symbols": symbols})

        elif path == "/api/screener_all":
            import screener_all as _sall
            self._json(_sall.all_stocks())

        elif path == "/api/macro":
            import macro as _macro
            self._json(_macro.macro())

        elif path == "/api/jobs":
            import jobs as _jobs
            self._json(_jobs.jobs(fresh=qs.get("fresh", ["0"])[0] == "1"))

        elif path == "/api/fund":
            import fundamentals as _fundamentals
            sym = qs.get("symbol", [""])[0]
            try:
                f = _fundamentals.profile(sym)
            except Exception:
                import traceback
                traceback.print_exc()
                self._json({"error": "fundamentals fetch failed"}, 502)
                return
            if not f:
                self._json({"error": "no as-filed fundamentals (US equities only)"}, 404)
                return
            self._json(f)

        elif path == "/api/bonds":
            sector = qs.get("sector", [None])[0]
            alias = {"GOVT": "Government", "CORP": "Corporate", "MUNI": "Municipal"}
            want = alias.get((sector or "").upper(), sector)
            out = []
            for sym in bondos.BONDS:
                q = md.quote(sym)
                if q and (not want or want == "ALL" or q["sector"] == want):
                    out.append(q)
            self._json({"bonds": out})

        elif path == "/api/bonds/analysis":
            sym = qs.get("symbol", [""])[0]
            if sym not in bondos.BONDS:
                self._json({"error": "unknown bond"}, 404)
                return
            self._json(bondos.analysis(sym))

        elif path == "/api/curve":
            tenors = ["3M", "2Y", "5Y", "10Y", "30Y"]
            syms = {"3M": "USGG3M Index", "2Y": "USGG2YR Index", "5Y": "USGG5YR Index",
                    "10Y": "USGG10YR Index", "30Y": "USGG30YR Index"}
            nowv = []
            for t in tenors:
                q = md.quote(syms[t])
                nowv.append(q["px"] if q else None)
            hist = []
            try:
                curve = livewire.treasury_curve()
                base = curve.get("10Y") or []
                if len(base) > 5:
                    stepv = max(1, len(base) // 26)
                    for i in range(0, len(base), stepv):
                        d = base[i][0]
                        y = []
                        for t in tenors:
                            v = next((b[1] for b in (curve.get(t) or []) if b[0] == d), None)
                            y.append(v)
                        hist.append({"date": d, "y": y})
            except Exception:
                pass
            self._json({"tenors": tenors, "now": nowv, "history": hist,
                        "burst": md._burst() > 1.0})

        elif path == "/api/stats":
            with md._lock:
                n_live = sum(1 for i in md.UNIVERSE.values() if i.source in ("live", "calc"))
            self._json({
                "uptime": int(time.time() - START), "ticks": TICKS[0],
                "requests": REQUESTS[0], "clients": len(CLIENTS),
                "alerts_fired": ALERTS_FIRED[0],
                "news": len(newsfeed.latest(1000)),
                "mode": MODE, "instruments": len(md.UNIVERSE),
                "live": n_live, "sim": len(md.UNIVERSE) - n_live,
                "live_poll": {"hit": LAST_POLL["hit"], "ts": int(LAST_POLL["ts"]),
                              "mapped": len(livewire.CNBC_MAP)},
                "caches": {"md_quote": len(md._quote_cache), "md_hist": len(md._hist_cache),
                           "live_hist": len(livewire._hist_cache), "eco_events": len(econ._EVENTS)},
            })

        elif path == "/api/options":
            sym = qs.get("symbol", [""])[0]
            ins = md.UNIVERSE.get(sym)
            q = md.quote(sym) if ins else None
            if not ins or ins.kind != "eq" or not q:
                self._json({"error": "no option chain for symbol (equities only)"}, 404)
                return
            # anchor the vol surface to REALIZED volatility from live history
            try:
                h = md.history(sym, "3M")
                closes = [b[4] for b in (h.get("bars") or [])]
                rv = None
                if len(closes) >= 30:
                    rets = [closes[i] / closes[i - 1] - 1 for i in range(1, len(closes))]
                    m = sum(rets) / len(rets)
                    rv = math.sqrt(sum((x - m) ** 2 for x in rets) / len(rets) * 252)
            except Exception:
                rv = None
            self._json(optmo.chain(ins, q["px"], md._burst(), realized_vol=rv))

        elif path == "/api/alerts":
            self._json({"alerts": ALERTS})

        elif path == "/api/alerts/add":
            sym = qs.get("symbol", [""])[0]
            op = qs.get("op", [""])[0]
            try:
                px = float(qs.get("px", [""])[0])
            except ValueError:
                px = None
            if sym not in md.UNIVERSE or op not in (">", "<", "%") \
                    or px is None or not math.isfinite(px) or px <= 0:
                self._json({"error": "need symbol, op (> < %) and positive finite px"}, 400)
                return
            if len(ALERTS) >= 200:
                self._json({"error": "alert limit reached — remove one first"}, 400)
                return
            q = md.quote(sym)
            if not q:      # live-only mode: instruments without a live source
                self._json({"error": "no live quote for symbol — cannot anchor alert"}, 400)
                return
            alert = {"id": int(time.time() * 1000), "symbol": sym, "op": op, "px": px,
                     "ref": q["px"] if op == "%" else None,
                     "created": int(time.time()), "triggered": None, "last": q["px"]}
            ALERTS.append(alert)
            save_alerts()
            self._json({"ok": True, "alert": alert, "alerts": ALERTS})

        elif path == "/api/alerts/remove":
            try:
                aid = int(qs.get("id", ["0"])[0])
            except ValueError:
                aid = 0
            ALERTS[:] = [a for a in ALERTS if a.get("id") != aid]
            save_alerts()
            self._json({"ok": True, "alerts": ALERTS})

        elif path == "/api/alerts/clear":
            ALERTS.clear()
            save_alerts()
            self._json({"ok": True, "alerts": ALERTS})

        elif path == "/api/prefs":
            key = qs.get("key", [""])[0]
            if not key:
                self._json({"error": "key required"}, 400)
                return
            self._json({"key": key, "value": prefstore.get(key)})

        elif path == "/api/alpha":
            import alpha as _alpha
            self._json(_alpha.state())

        elif path == "/api/alpha/start":
            import alpha as _alpha
            self._json(_alpha.start(qs.get("market", ["nasdaq"])[0]))

        elif path == "/api/qull":
            import alpha as _alpha
            st = _alpha.state()
            st["results"] = st.get("qull") or []     # same shape as /api/alpha
            self._json(st)

        elif path == "/api/qull/bars":
            import alpha as _alpha
            sym = (qs.get("sym", [""])[0] or "").upper()
            self._json({"symbol": sym, "bars": _alpha.hover_bars(sym)})

        elif path == "/api/qull/backtest":
            import alpha as _alpha
            if qs.get("go", ["0"])[0] == "1":
                _alpha.start_qbt()
            self._json({"qbt": _alpha.state().get("qbt")})

        elif path == "/api/alpha/backtest":
            import alpha as _alpha
            if qs.get("go", ["0"])[0] == "1":
                _alpha.start_backtest()
            self._json({"backtest": _alpha.state().get("backtest")})

        elif path == "/api/stream":
            self._stream(qs)

        else:
            self._json({"error": "unknown endpoint"}, 404)

    # -- SSE -----------------------------------------------------------------
    def _stream(self, qs):
        symbols = set()
        raw = qs.get("symbols", [""])[0]
        for part in unquote(raw).split(","):
            part = part.strip()
            if part:
                symbols.add(part)
        symbols = set(list(symbols)[:64])      # each watched symbol costs a quote/tick
        client = register(symbols)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            hello = json.dumps({"type": "hello", "symbols": sorted(symbols)})
            self.wfile.write(f"event: hello\ndata: {hello}\n\n".encode())
            self.wfile.flush()
            while client.alive:
                try:
                    msg = client.q.get(timeout=15)
                    self.wfile.write(f"data: {msg}\n\n".encode())
                except queue.Empty:
                    self.wfile.write(b": hb\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            unregister(client)

    # -- dispatch --------------------------------------------------------------
    def _host_ok(self):
        if not STRICT_HOST:
            return True
        h = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        return h in ("localhost", "127.0.0.1", "::1")

    def do_GET(self):
        if not self._host_ok():
            self._json({"error": "bad host"}, 403)
            return
        try:
            u = urlparse(self.path)
            if u.path.startswith("/api/"):
                self._api(u.path, parse_qs(u.query))
            else:
                self._static(u.path)
        except BrokenPipeError:
            pass
        except Exception:
            import traceback
            traceback.print_exc()
            try:
                self._json({"error": "internal error"}, 500)   # never leak internals
            except Exception:
                pass

    def do_POST(self):
        if not self._host_ok():
            self._json({"error": "bad host"}, 403)
            return
        try:
            u = urlparse(self.path)
            if u.path != "/api/prefs":
                self._json({"error": "unknown endpoint"}, 404)
                return
            n = int(self.headers.get("Content-Length") or 0)
            if n > 1_000_000:
                self._json({"error": "payload too large"}, 413)
                return
            # a client that declares N bytes and stalls must not pin a thread
            try:
                self.connection.settimeout(15)
            except Exception:
                pass
            raw = self.rfile.read(n) if n else b"{}"
            try:
                body = json.loads(raw or b"{}")
            except (ValueError, UnicodeDecodeError):
                self._json({"error": "invalid JSON body"}, 400)   # no internals leaked
                return
            if not isinstance(body, dict):
                self._json({"error": "JSON object required"}, 400)
                return
            key = str(body.get("key") or "")[:40]
            if not key:
                self._json({"error": "key required"}, 400)
                return
            try:
                prefstore.set(key, body.get("value"))
            except ValueError as e:
                self._json({"error": str(e)}, 400)
                return
            self._json({"ok": True})
        except socket.timeout:
            self._json({"error": "request body timed out"}, 408)
        except Exception:
            self._json({"error": "internal error"}, 500)     # never leak internals



_ASSET_STAMP = {"ts": 0.0, "val": ""}

def _asset_stamp():
    """Newest mtime under web/js and web/css — version query for index.html."""
    import time as _t
    now = _t.time()
    if now - _ASSET_STAMP["ts"] < 30:
        return _ASSET_STAMP["val"]
    newest = 0.0
    try:
        for d in ("js", "css"):
            dp = WEB / d
            if dp.is_dir():
                for f in dp.iterdir():
                    try:
                        newest = max(newest, f.stat().st_mtime)
                    except OSError:
                        pass
    except Exception:
        pass
    _ASSET_STAMP["ts"] = now
    _ASSET_STAMP["val"] = str(int(newest)) if newest else "1"
    return _ASSET_STAMP["val"]


class TerminalHTTPServer(ThreadingHTTPServer):
    """Thread-per-connection with a real accept backlog — the socketserver
    default of 5 refuses connections outright under concurrent load."""
    daemon_threads = True
    request_queue_size = 128


def main():
    if MODE != "sim":
        try:
            n = livewire.poll()          # real prices BEFORE seeding news/history
            print(f"live data: first poll applied {n} quotes", file=sys.stderr)
        except Exception as e:
            print("initial live poll failed:", e, file=sys.stderr)
    try:
        import alpha as _alpha
        _alpha.start_autorefresh()   # nightly 17:30 ET cache + ranking refresh
    except Exception as e:
        print("alpha auto-refresh unavailable:", e, file=sys.stderr)
    restored = md.restore_discovered(prefstore.get("discovered"))
    if restored:
        print(f"discovered symbols restored: {restored}", file=sys.stderr)
    if not LIVE_ONLY:
        newsfeed.seed()
    threading.Thread(target=tick_loop, daemon=True).start()
    if not LIVE_ONLY:
        threading.Thread(target=news_loop, daemon=True).start()
    threading.Thread(target=live_loop, daemon=True).start()
    if not LIVE_ONLY:
        threading.Thread(target=eco_loop, daemon=True).start()

    def yrange_loop():
        """Warm/refresh the 1-year series used for 52-week ranges (background:
        network fetches must never run inside a quote under the market lock)."""
        while True:
            for sym in list(md.UNIVERSE):
                try:
                    md.refresh_yearly(sym)
                except Exception:
                    pass
                time.sleep(0.05)
            time.sleep(60)

    threading.Thread(target=yrange_loop, daemon=True).start()
    try:
        import congress as _congress
        _congress.start_refresher(1800)     # STOCK Act PTR scan, then every 30 min
    except Exception as e:
        print("congress feed unavailable:", e, file=sys.stderr)
    try:
        import insiders as _insiders
        _insiders.start_refresher(6 * 3600)  # Form 4 universe scan, then every 6h
    except Exception as e:
        print("insiders feed unavailable:", e, file=sys.stderr)
    try:
        import whales as _whales
        _whales.start_refresher(12 * 3600)   # cross-fund overlap build, then every 12h
    except Exception as e:
        print("whales overlap unavailable:", e, file=sys.stderr)
    # localhost service: bind the loopback interface unless a LAN-facing host
    # is requested explicitly (the API has no auth — never default-expose it)
    host = os.environ.get("HOST", "127.0.0.1")
    httpd = TerminalHTTPServer((host, PORT), Handler)
    print(f"Bloomberg Terminal clone  →  http://localhost:{PORT}   (data mode: {MODE}"
          + (", REAL DATA ONLY" if LIVE_ONLY else "") + ")")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")


if __name__ == "__main__":
    main()

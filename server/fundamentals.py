"""Fundamentals — as-filed SEC XBRL (companyfacts), keyless, no vendor.

Every statement number is read from the issuer's own 10-K/10-Q XBRL data
via data.sec.gov/api/xbrl/companyfacts. Annual rows come from 10-K filings
(fiscal periods of ~a year, newest filing wins per period); quarterly rows
from 10-Qs. Missing concepts stay None — nothing is estimated or filled in.
Comps compute live-price multiples (market cap from the streaming quote)
over as-filed fiscal-year fundamentals for sector peers.
"""
import json
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import live as _lw
import market_data as _md

_UA = _lw.SEC_UA
_lock = threading.Lock()
_FACTS = {}            # cik -> (ts, parsed facts)   (24h cache; files are 1-10MB)
_LOCK_FETCH = threading.Semaphore(3)   # companyfacts payloads are heavy


# Concept aliases: filers pick different tags for the same idea. First
# present wins. Missing = None downstream, never a guess.
_ALIASES = {
    "revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet",
                "RegulatedAndUnregulatedOperatingRevenue"],
    "gross_profit": ["GrossProfit"],
    "net_income": ["NetIncomeLoss"],
    "eps": ["EarningsPerShareDiluted"],
    "assets": ["Assets"],
    "liabilities": ["Liabilities", "LiabilitiesAndStockholdersEquity"],
    "cash": ["CashAndCashEquivalentsAtCarryingValue",
             "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"],
    "debt": ["LongTermDebtNoncurrent"],
    "equity": ["StockholdersEquity",
               "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
}


def _get(url, timeout=30):
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(30_000_000).decode(errors="replace")


def _facts(cik):
    now = time.time()
    with _lock:
        hit = _FACTS.get(cik)
        if hit and now - hit[0] < 24 * 3600:
            return hit[1]
    with _LOCK_FETCH:
        d = json.loads(_get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(cik):010d}.json"))
    facts = d.get("facts", {})
    with _lock:
        _FACTS[cik] = (now, facts)
    return facts


def _concept(facts, names):
    """Merge observations across every alias tag — filers switch tags over
    time (Apple left 'Revenues' for 'RevenueFromContractWithCustomer...' in
    2018), so first-present would strand history. Dedupe happens per-period
    downstream, newest filing wins."""
    merged = []
    seen = set()
    for n in names:
        for tax in ("us-gaap", "ifrs-full"):
            node = (facts.get(tax) or {}).get(n)
            if not node or not node.get("units"):
                continue
            units = node["units"]
            key = "USD/shares" if "USD/shares" in units else list(units.keys())[0]
            for e in units[key]:
                sig = (e.get("start"), e.get("end"), e.get("val"), e.get("form"), e.get("filed"))
                if sig in seen:
                    continue
                seen.add(sig)
                merged.append(e)
    return merged


def _annual(entries, years=6):
    """Fiscal-year values from 10-K observations: duration ~1y, newest filing wins."""
    best = {}
    for e in entries:
        try:
            start = date.fromisoformat(e["start"])
            end = date.fromisoformat(e["end"])
            if e.get("form") != "10-K" or (end - start).days < 330:
                continue
        except (KeyError, ValueError):
            continue
        prev = best.get(end)
        if prev is None or e.get("filed", "") >= prev.get("filed", ""):
            best[end] = e
    out = [{"end": end.isoformat(), "fy": e.get("fy") or end.year, "val": e["val"],
            "filed": e.get("filed")} for end, e in sorted(best.items())]
    return out[-years:]


def _quarterly(entries, n=8):
    """Latest quarterly observations from 10-Q filings, deduped by period end."""
    best = {}
    for e in entries:
        try:
            start = date.fromisoformat(e["start"])
            end = date.fromisoformat(e["end"])
            if e.get("form") != "10-Q" or not (60 <= (end - start).days <= 120):
                continue
        except (KeyError, ValueError):
            continue
        prev = best.get(end)
        if prev is None or e.get("filed", "") >= prev.get("filed", ""):
            best[end] = e
    out = [{"end": end.isoformat(), "val": e["val"]} for end, e in sorted(best.items())]
    return out[-n:]


def _instant(entries, years=8, forms=("10-K",)):
    """Balance-sheet observations: no start, one instant per filing."""
    best = {}
    for e in entries:
        end = e.get("end")
        try:
            if not end or e.get("form") not in forms or e.get("start"):
                continue
            end = date.fromisoformat(end)
        except (KeyError, ValueError):
            continue
        prev = best.get(end)
        if prev is None or e.get("filed", "") >= prev.get("filed", ""):
            best[end] = e
    out = [{"end": end.isoformat(), "val": e["val"]} for end, e in sorted(best.items())]
    return out[-years:]


def _row(facts, key, years=6, quarterly=False):
    entries = _concept(facts, _ALIASES[key])
    if not entries:
        return None
    if quarterly:
        return _quarterly(entries)
    got = _annual(entries, years=years)
    if got:
        return got
    got = _instant(entries, years=years + 2)            # balance-sheet concepts
    if got:
        return got
    # some filers (e.g. XOM) post no 10-K facts at all — 10-Q instants only
    return _instant(entries, years=years + 2, forms=("10-K", "10-Q"))


def _peers(symbol, limit=6):
    """Universe peers in the same sector (the comps set), self first."""
    ins = _md.UNIVERSE.get(symbol)
    if not ins:
        return [symbol]
    peers = [s for s, i in _md.UNIVERSE.items()
             if i.kind == "eq" and i.sector == ins.sector and i.sector != "ETF"]
    peers.sort(key=lambda s: -( _md.UNIVERSE[s].shares or 0))   # biggest peers first
    out = [symbol] + [s for s in peers if s != symbol]
    return out[:limit]


def profile(symbol):
    """Full fundamentals + comps for one universe equity. None if not resolvable."""
    sym = (symbol or "").strip()
    if sym not in _md.UNIVERSE:
        return None
    ins = _md.UNIVERSE[sym]
    if ins.kind != "eq" or ins.sector == "ETF":
        return None
    try:
        import live as _l
        m = _l._sec_master().get(sym.split()[0])
    except Exception:
        m = None
    if not m or not m.get("cik"):
        return None
    cik = str(m["cik"]).zfill(10)
    facts = _facts(cik)

    metrics = {k: _row(facts, k, years=6) for k in _ALIASES}
    rev = metrics.get("revenue")
    fy_ends = sorted({r["end"] for r in (rev or [])})[-6:]   # ascending timeline
    quarterly_fallback = False
    if not fy_ends:
        # filer publishes no 10-K facts (XOM-style): show as-filed quarters
        q_rev = _row(facts, "revenue", quarterly=True) or []
        fy_ends = [r["end"] for r in q_rev[-6:]]       # full dates — client labels Q-ends
        metrics = {k: _row(facts, k, years=6, quarterly=True) for k in _ALIASES}
        rev = metrics.get("revenue")
        quarterly_fallback = bool(fy_ends)

    def lut_for(metric, tol_days=45):
        """{end: val}; instants (balance sheet) match the nearest date within tol."""
        got = metrics.get(metric) or []
        exact = {r["end"]: r["val"] for r in got}
        if exact:
            return exact
        from datetime import timedelta
        dated = []
        for r in got:
            try:
                dated.append((date.fromisoformat(r["end"]), r["val"]))
            except (KeyError, ValueError):
                continue
        def near(end_s):
            try:
                d0 = date.fromisoformat(end_s)
            except ValueError:
                return None
            best = min(dated, key=lambda dv: abs((dv[0] - d0).days), default=None)
            return best[1] if best and abs((best[0] - d0).days) <= tol_days else None
        return near

    rows = []
    labels = [("Revenue", "revenue"), ("Gross Profit", "gross_profit"),
              ("Net Income", "net_income"), ("EPS (diluted)", "eps"),
              ("Total Assets", "assets"), ("Cash", "cash"),
              ("Total Debt", "debt"), ("Equity", "equity")]
    for label, key in labels:
        lut = lut_for(key)
        vals = [lut.get(e) if isinstance(lut, dict) else lut(e) for e in fy_ends]
        rows.append({"label": label, "vals": vals,
                     "fmt": "eps" if key == "eps" else "usd"})

    q_eps = _row(facts, "eps", quarterly=True)
    q_rev = _row(facts, "revenue", quarterly=True)
    quarters = []
    for i, q in enumerate(q_eps or []):
        quarters.append({"end": q["end"], "eps": q["val"],
                         "revenue": (q_rev[i]["val"] if q_rev and i < len(q_rev)
                                     and q_rev[i]["end"] == q["end"] else None)})

    shares_out = None
    dei = (facts.get("dei") or {}).get("EntityCommonStockSharesOutstanding", {})
    if dei.get("units"):
        arr = list(dei["units"].values())[0]
        if arr:
            shares_out = arr[-1].get("val")

    # comps: live market cap over the latest as-filed fiscal year
    def comp_row(peer):
        try:
            pin = _md.UNIVERSE[peer]
            pm = _l2 = None
            import live as _l
            pm = _l._sec_master().get(peer.split()[0])
            if not pm or not pm.get("cik"):
                return None
            pf = _facts(str(pm["cik"]).zfill(10))
            def annual_or_ttm(key):
                got = _row(pf, key, years=1)
                if got:
                    return got[-1]["val"], str(got[-1].get("fy") or got[-1]["end"][:4])
                qs = _row(pf, key, quarterly=True)
                if qs and len(qs) >= 4:
                    return sum(q["val"] for q in qs[-4:]), "TTM"
                return None, None
            rev, fy_rev = annual_or_ttm("revenue")
            ni, _ = annual_or_ttm("net_income")
            eq_e = _row(pf, "equity", years=1)
            debt_e = _row(pf, "debt", years=1)
            eps_e = _row(pf, "eps", years=1)
            fy = fy_rev
            end = None
            eq = eq_e[-1]["val"] if eq_e else None
            debt = debt_e[-1]["val"] if debt_e else 0
            epsv = eps_e[-1]["val"] if eps_e else None
            q = _md.quote(peer)
            cap = (q or {}).get("cap")
            out = {"ticker": peer.split()[0], "name": pin.name,
                   "fy": str(fy) if fy else "—",
                   "mktcap": cap, "revenue": rev, "net_income": ni, "equity": eq}
            out["pe"] = round(cap / ni, 1) if (cap and ni and ni > 0) else None
            out["ps"] = round(cap / rev, 1) if (cap and rev) else None
            out["pb"] = round(cap / eq, 1) if (cap and eq and eq > 0) else None
            out["de"] = round(debt / eq, 2) if (debt and eq) else None
            out["end"] = end
            return out
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=4) as ex:
        comps = [c for c in ex.map(comp_row, _peers(symbol)) if c]
    comps.sort(key=lambda c: (c["ticker"] != symbol.split()[0], -(c.get("mktcap") or 0)))

    note = ("AS-FILED SEC XBRL (10-K/10-Q) — MISSING CONCEPTS STAY BLANK; "
            "MULTIPLES USE LIVE MARKET CAP OVER LATEST FISCAL YEAR")
    if quarterly_fallback:
        note = ("FILER PUBLISHES NO 10-K FACTS — SHOWING AS-FILED 10-Q QUARTERS; "
                + note)
    return {"source": "live", "name": ins.name, "ticker": sym.split()[0], "cik": cik,
            "quarterly_fallback": quarterly_fallback,
            "note": note,
            "years": [e[:4] for e in fy_ends], "rows": rows,
            "quarters": quarters, "shares_out": shares_out, "comps": comps}

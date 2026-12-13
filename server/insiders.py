"""Insider buying — SEC Form 4 open-market purchases for the terminal universe.

Corporate officers, directors and 10% owners must file Form 4 within two
business days of trading. This feed scans the terminal's equity universe
(~160 operating companies, tickers resolved via the SEC master), pulls each
issuer's recent Form 4 filings from the submissions API, and parses the
ownership XML for open-market buys (transaction code P, acquired=A).
The headline signal is the CLUSTER: multiple insiders buying the same name
inside the trailing window.

All data is read from the filings themselves; forms that fail to download
or parse are skipped, never guessed. Archives fetches are paced to stay
well inside EDGAR fair access, and cached forever (filings are immutable).
"""
import json
import re
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import live as _lw
import market_data as _md

_UA = _lw.SEC_UA
_lock = threading.Lock()
_pace = threading.Lock()       # global Archives pacing gate (shared across workers)
_last_hit = [0.0]              # last Archives request time
_sub_cache = {}        # cik -> (ts, [form-4 filings within window])
_form_cache = {}       # (cik, adsh) -> parsed form or None
_snapshot = {"updated": None, "scanning": False, "trades": [], "clusters": []}
_scan_lock = threading.Lock()
_WINDOW_DAYS = 21


def _archives_get(url, timeout=15, raw=False):
    """Rate-limit ALL Archives requests process-wide — the thread pool would
    otherwise multiply per-worker sleeps into a burst and trip EDGAR's 403s."""
    with _pace:
        wait = 0.4 - (time.time() - _last_hit[0])
        if wait > 0:
            time.sleep(wait)
        try:
            return _get(url, timeout=timeout, raw=raw)
        except urllib.error.HTTPError as e:
            if e.code == 403:
                time.sleep(3)                  # throttled: slow the whole queue
            raise
        finally:
            _last_hit[0] = time.time()

_BULK = "https://www.sec.gov/files/company_tickers.json"


def _get(url, timeout=15, raw=False):
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        b = r.read(30_000_000)
    return b if raw else b.decode(errors="replace")


def _universe_ciks():
    """{ticker: cik} for operating companies in the universe (ETFs excluded)."""
    out = {}
    try:
        import live as _l
        master = _l._sec_master()
    except Exception:
        return out
    for sym, ins in list(_md.UNIVERSE.items()):
        if ins.kind != "eq" or ins.sector == "ETF":
            continue
        t = sym.split()[0]
        m = master.get(t)
        if m and m.get("cik"):
            out[t] = str(m["cik"]).zfill(10)
    return out


def _recent_form4s(cik, window_days=_WINDOW_DAYS):
    """Form 4 accessions filed in the trailing window, from submissions API."""
    now = time.time()
    with _lock:
        hit = _sub_cache.get(cik)
        if hit and now - hit[0] < 24 * 3600:
            return hit[1]
    cutoff = (date.today() - timedelta(days=window_days + 7)).isoformat()
    d = json.loads(_get(f"https://data.sec.gov/submissions/CIK{cik}.json"))
    rec = d["filings"]["recent"]
    out = []
    for i in range(len(rec["form"])):
        if rec["form"][i] == "4" and rec["filingDate"][i] >= cutoff:
            out.append({"adsh": rec["accessionNumber"][i], "filed": rec["filingDate"][i]})
    with _lock:
        _sub_cache[cik] = (now, out)
    return out


def _loc(tag):
    return tag.rsplit('}', 1)[-1]


def _parse_form4(xml_bytes):
    """(owner, role, ticker, [buys]) from one ownership XML. None if unusable."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None
    issuer, owner, rel = {}, {}, {}
    buys = []
    for el in root.iter():
        n = _loc(el.tag)
        if n == "issuer":
            issuer = {_loc(c.tag): (c.text or "").strip() for c in el}
        elif n == "reportingOwner":
            owner = {_loc(c.tag): (c.text or "").strip() for c in el}
            for c in el:
                if _loc(c.tag) == "reportingOwnerId":
                    for g in c:
                        if _loc(g.tag) == "rptOwnerName" and g.text:
                            owner["reportingOwnerName"] = g.text.strip()
        elif n == "reportingOwnerRelationship":
            rel = {_loc(c.tag): (c.text or "").strip() for c in el}
        elif n == "nonDerivativeTransaction":
            # SEC XSD: transactionCode lives inside <transactionCoding>;
            # shares/price/A-D live inside <transactionAmounts>. Walk the
            # subtree and take the first occurrence of each target.
            row = {"code": "", "ad": "", "shares": 0.0, "px": None, "date": None}
            seen = set()
            for c in el.iter():
                cn = _loc(c.tag)
                if cn in seen:
                    continue
                if cn == "transactionCode":
                    row["code"] = (c.text or "").strip()
                    seen.add(cn)
                elif cn == "transactionShares":
                    for g in c:
                        if _loc(g.tag) == "value":
                            try:
                                row["shares"] = float((g.text or "0").replace(",", "") or 0)
                            except ValueError:
                                pass
                    seen.add(cn)
                elif cn == "transactionPricePerShare":
                    for g in c:
                        if _loc(g.tag) == "value":
                            try:
                                row["px"] = float((g.text or "0").replace(",", "") or 0)
                            except ValueError:
                                pass
                    seen.add(cn)
                elif cn == "transactionAcquiredDisposedCode":
                    for g in c:
                        if _loc(g.tag) == "value":
                            row["ad"] = (g.text or "").strip()
                    seen.add(cn)
                elif cn == "transactionDate":
                    for g in c:
                        if _loc(g.tag) == "value" and g.text:
                            try:
                                row["date"] = datetime.strptime(g.text.strip(), "%m/%d/%Y").date()
                            except ValueError:
                                pass
                    seen.add(cn)
            if row["code"] == "P" and row["ad"] in ("A", "1") and row["shares"] > 0:
                buys.append(row)
    if not buys:
        return None
    role = ("Director" if rel.get("isDirector") == "1" else
            "10% Owner" if rel.get("isTenPercentOwner") == "1" else
            f"Officer ({rel['officerTitle']})" if rel.get("officerTitle") else "Insider")
    return {"owner": owner.get("reportingOwnerName") or "Insider",
            "role": role,
            "issuer": issuer.get("issuerName") or "",
            "ticker": issuer.get("issuerTradingSymbol") or None,
            "buys": buys}


def _form4(cik, adsh):
    """Parsed form dict, None (parsed: no qualifying buys), or False
    (fetch failed — NOT cached, retried on the next scan)."""
    key = (cik, adsh)
    with _lock:
        hit = _form_cache.get(key)
    if hit is not None:
        return hit
    try:
        idx = json.loads(_archives_get(f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{adsh.replace('-', '')}/index.json"))
        xmls = [it["name"] for it in idx["directory"]["item"]
                if it["name"].lower().endswith(".xml")]
        # the ownership doc is the primary_doc xml (rendered xsl copies excluded)
        pick = next((n for n in xmls if "primary_doc" in n.lower()), xmls[0] if xmls else None)
        if not pick:
            out = None
        else:
            out = _parse_form4(_archives_get(
                f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{adsh.replace('-', '')}/{pick}",
                raw=True))
    except Exception:
        return False
    with _lock:
        _form_cache[key] = out
    return out


def _scan_once():
    global _snapshot
    if not _scan_lock.acquire(False):
        return
    try:
        _snapshot = dict(_snapshot, scanning=True)
        ciks = _universe_ciks()
        cutoff = date.today() - timedelta(days=_WINDOW_DAYS)
        trades = []
        stats = {"forms": 0, "failed": 0}

        stats_lock = threading.Lock()

        def one(item):
            ticker, cik = item
            try:
                filings = _recent_form4s(cik)
            except Exception:
                return []
            out = []
            for f in filings:
                with stats_lock:
                    stats["forms"] += 1
                parsed = _form4(cik, f["adsh"])
                if parsed is False:            # fetch failed this cycle
                    with stats_lock:
                        stats["failed"] += 1
                    continue
                if not parsed:
                    continue
                for b in parsed["buys"]:
                    d = b["date"] or date.fromisoformat(f["filed"])
                    if d < cutoff:
                        continue
                    out.append({
                        "ticker": parsed["ticker"] or ticker,
                        "issuer": parsed["issuer"],
                        "owner": parsed["owner"],
                        "role": parsed["role"],
                        "shares": b["shares"],
                        "px": b["px"],
                        "value": b["shares"] * (b["px"] or 0),
                        "tx_date": d.isoformat(),
                        "filed": f["filed"],
                        "adsh": f["adsh"],
                        "url": (f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/"
                                f"{f['adsh'].replace('-', '')}/{f['adsh']}-index.htm"),
                    })
            return out

        with ThreadPoolExecutor(max_workers=8) as ex:
            for rows in ex.map(one, list(ciks.items())):
                trades.extend(rows)
        trades.sort(key=lambda t: (t["filed"], t["tx_date"]), reverse=True)

        clusters = {}
        for t in trades:
            c = clusters.setdefault(t["ticker"], {"ticker": t["ticker"],
                                                  "issuer": t["issuer"],
                                                  "owners": set(), "buys": 0,
                                                  "value": 0.0, "last": None})
            c["owners"].add(t["owner"])
            c["buys"] += 1
            c["value"] += t["value"]
            if c["last"] is None or t["tx_date"] > c["last"]:
                c["last"] = t["tx_date"]
        cl = [dict(c, owners=len(c["owners"])) for c in clusters.values()]
        cl.sort(key=lambda c: (-c["owners"], -c["value"]))
        _snapshot = {"updated": datetime.now(), "scanning": False,
                     "trades": trades, "clusters": cl,
                     "forms": stats["forms"], "failed": stats["failed"],
                     "issuers": len(ciks)}
    finally:
        _scan_lock.release()
        _snapshot = dict(_snapshot, scanning=False)


def start_refresher(interval=6 * 3600):
    def loop():
        while True:
            try:
                _scan_once()
            except Exception:
                pass
            time.sleep(interval)
    threading.Thread(target=loop, daemon=True).start()


def snapshot(limit=250):
    with _lock:
        trades = list(_snapshot["trades"])
        clusters = list(_snapshot["clusters"])
    return {"source": "live",
            "note": ("SEC FORM 4 — OPEN-MARKET INSIDER PURCHASES (CODE P), "
                     "TRAILING 21 DAYS, TERMINAL UNIVERSE"),
            "updated": (_snapshot["updated"].strftime("%Y-%m-%d %H:%M")
                        if _snapshot["updated"] else None),
            "scanning": _snapshot["scanning"],
            "count": len(trades),
            "forms": _snapshot.get("forms", 0),
            "failed": _snapshot.get("failed", 0),
            "issuers": _snapshot.get("issuers", 0),
            "clusters": clusters[:12],
            "trades": trades[:limit]}

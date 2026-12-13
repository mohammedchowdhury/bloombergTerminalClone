"""Real whale watch — SEC Form 13F-HR institutional holdings, straight from EDGAR.

What the big managers held at the last quarter end, and — by diffing their two
most recent quarterly filings — what they were actually buying and selling.
No invented data: filers, issuers, share counts and values are read from the
filings themselves. Reported values are full dollars (the SEC switched from
thousands effective Jan 2023). CIKs below were each verified against EDGAR's
company search and submissions API (name match + 13F-HR history).
"""
import json
import re
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import live as _lw            # reuses the SEC fair-access User-Agent

_UA = _lw.SEC_UA
_sub_cache = {}                # cik -> (ts, submissions)
_info_cache = {}               # (cik, accession) -> (ts, positions)
_lock = threading.Lock()
_TTL = 24 * 3600               # filings are quarterly; a day is generous

# 13F filer CIKs, verified live against EDGAR (entity name + 13F-HR history)
WHALE_FUNDS = [
    ("BERKSHIRE",     "0001067983", "Berkshire Hathaway"),
    ("BRIDGEWATER",   "0001350694", "Bridgewater Associates"),
    ("CITADEL",       "0001423053", "Citadel Advisors"),
    ("MILLENNIUM",    "0001273087", "Millennium Management"),
    ("POINT72",       "0001603466", "Point72 Asset Management"),
    ("APPALOOSA",     "0001006438", "Appaloosa Management"),
    ("SOROS",         "0001029160", "Soros Fund Management"),
    ("PERSHING",      "0001336528", "Pershing Square"),
    ("COATUE",        "0001135730", "Coatue Management"),
    ("TIGER",         "0001167483", "Tiger Global"),
    ("THIRDPOINT",    "0001040273", "Third Point"),
    ("D1",            "0001747057", "D1 Capital Partners"),
    ("LONEPINE",      "0001061165", "Lone Pine Capital"),
    ("VIKING",        "0001103804", "Viking Global Investors"),
    ("TUDOR",         "0000923093", "Tudor Investment"),
    ("ELLIOTT",       "0001791786", "Elliott Investment Management"),
    ("TWOSIGMA",      "0001179392", "Two Sigma Investments"),
    ("KINGSTREET",    "0001218199", "King Street Capital"),
    ("FARALLON",      "0000909661", "Farallon Capital"),
    ("RENAISSANCE",   "0001037389", "Renaissance Technologies"),
]


def _get(url, timeout=12):
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(30_000_000)


def _thirteenfs(cik):
    """[(accession, filed, period)] for the fund's 13F-HR filings, newest first."""
    now = time.time()
    with _lock:
        hit = _sub_cache.get(cik)
        if hit and now - hit[0] < _TTL:
            return hit[1]
    d = json.loads(_get(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json"))
    rec = d["filings"]["recent"]
    out = [(rec["accessionNumber"][i], rec["filingDate"][i], rec["reportDate"][i])
           for i in range(len(rec["form"])) if rec["form"][i] == "13F-HR"]
    with _lock:
        _sub_cache[cik] = (now, out)
    return out


def parse_infotable(xml_bytes):
    """Namespace-agnostic 13F info-table parser.

    Returns {cusip: {'issuer', 'class', 'shares', 'value'}} with rows
    aggregated by CUSIP (funds may split one issuer across rows, and vendors
    rename issuers between quarters — the CUSIP is the position's identity;
    name/class are display labels from the filing). Malformed rows are
    skipped rather than guessed at."""
    root = ET.fromstring(xml_bytes)

    def loc(tag):
        return tag.rsplit('}', 1)[-1]

    pos = {}
    for el in root.iter():
        if loc(el.tag) != "infoTable":
            continue
        row = {}
        for ch in el:
            name = loc(ch.tag)
            if name == "shrsOrPrnAmt":            # shares live one level down
                for g in ch:
                    row[loc(g.tag)] = (g.text or "").strip()
            else:
                row[name] = (ch.text or "").strip()
        try:
            shares = float(row.get("sshPrnamt") or 0)
            value = float(row.get("value") or 0)
            issuer = row.get("nameOfIssuer")
            if not issuer:
                continue
        except (TypeError, ValueError):
            continue
        cusip = row.get("cusip") or f"?{issuer.lower()}|{row.get('titleOfClass') or ''}"
        cur = pos.setdefault(cusip, {"issuer": issuer, "class": row.get("titleOfClass") or "",
                                     "shares": 0.0, "value": 0.0})
        cur["shares"] += shares
        cur["value"] += value
    return pos


def _positions(cik, accession):
    """Parsed info table for one filing, cached. {} when unreadable."""
    key = (cik, accession)
    now = time.time()
    with _lock:
        hit = _info_cache.get(key)
        if hit and now - hit[0] < _TTL:
            return hit[1]
    folder = accession.replace("-", "")
    idx = json.loads(_get(f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{folder}/index.json"))
    names = [it.get("name") or "" for it in idx["directory"]["item"]]
    xmls = [n for n in names if n.lower().endswith(".xml") and "primary_doc" not in n.lower()]
    pick = None
    for n in xmls:                                    # conventional naming first
        if "infotable" in n.lower() or n.lower().endswith("infotable.xml"):
            pick = n
            break
    if pick is None and xmls:
        pick = xmls[0]
    if pick is None:
        return {}
    raw = _get(f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{folder}/{pick}")
    try:
        pos = parse_infotable(raw)
    except ET.ParseError:
        return {}
    with _lock:
        _info_cache[key] = (now, pos)
    return pos


def diff_positions(latest, prior):
    """Tag every position (by CUSIP) that changed between two quarters.

    Returns rows sorted by the money that matters — NEW/ADDED by latest value,
    TRIMMED/EXITED by prior value — so the top of the list is the big action.
    Issuer/class labels come from the newest filing that reported the CUSIP."""
    rows = []
    for cusip in set(latest) | set(prior):
        new, old = latest.get(cusip), prior.get(cusip)
        n_sh = new["shares"] if new else 0.0
        o_sh = old["shares"] if old else 0.0
        if new and old and abs(n_sh - o_sh) < 1.0:
            continue                                   # unchanged position
        tag = ("NEW" if not old else "EXITED" if not new
               else "ADDED" if n_sh > o_sh else "TRIMMED")
        label = new or old
        rows.append({
            "issuer": label["issuer"], "class": label["class"],
            "shares": round(n_sh), "prev_shares": round(o_sh),
            "delta": round(n_sh - o_sh),
            "pct": (round((n_sh - o_sh) / o_sh * 100, 1) if o_sh else None),
            "value": round(new["value"]) if new else 0,
            "prev_value": round(old["value"]) if old else 0,
            "tag": tag,
        })
    rows.sort(key=lambda r: -(r["value"] if r["tag"] in ("NEW", "ADDED") else r["prev_value"]))
    return rows


def profile(key):
    """Full whale profile: positions + quarter-over-quarter activity."""
    f = {k: (cik, name) for k, cik, name in WHALE_FUNDS}.get((key or "").upper())
    if not f:
        return None
    cik, name = f
    out = {"fund": key.upper(), "name": name, "cik": cik, "source": "live",
           "note": "SEC 13F-HR — quarter-end holdings, filed ~45 days after quarter end"}
    try:
        filings = _thirteenfs(cik)[:2]
    except Exception:
        out["error"] = "SEC FILINGS FETCH FAILED"
        return out
    if not filings:
        out["error"] = "NO 13F FILINGS FOUND"
        return out
    latest_acc, latest_filed, latest_period = filings[0]
    latest = _positions(cik, latest_acc)
    out["period"] = latest_period
    out["filed"] = latest_filed
    out["filing_url"] = (f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/"
                         f"{latest_acc.replace('-', '')}/{latest_acc}-index.htm")
    rows = [{"issuer": v["issuer"], "class": v["class"], "shares": round(v["shares"]),
             "value": round(v["value"])} for v in latest.values()]
    rows.sort(key=lambda r: -r["value"])
    total = sum(r["value"] for r in rows)
    out["total_value"] = round(total)
    out["n_positions"] = len(rows)
    out["positions"] = rows[:40]
    if len(filings) > 1:
        prior = _positions(cik, filings[1][0])
        if prior:
            act = diff_positions(latest, prior)
            out["prior_period"] = filings[1][2]
            out["activity"] = act[:40]
            out["n_new"] = sum(1 for a in act if a["tag"] == "NEW")
            out["n_added"] = sum(1 for a in act if a["tag"] == "ADDED")
            out["n_trimmed"] = sum(1 for a in act if a["tag"] == "TRIMMED")
            out["n_exited"] = sum(1 for a in act if a["tag"] == "EXITED")
    return out


def funds():
    """Whale fund list with the latest 13F filing date each, parallel + cached."""
    def one(item):
        key, cik, name = item
        try:
            fs = _thirteenfs(cik)
            return {"fund": key, "name": name, "cik": cik,
                    "filed": fs[0][1] if fs else None,
                    "period": fs[0][2] if fs else None}
        except Exception:
            return {"fund": key, "name": name, "cik": cik, "filed": None, "period": None}

    with ThreadPoolExecutor(max_workers=6) as ex:
        rows = list(ex.map(one, WHALE_FUNDS))
    return {"source": "live", "note": "SEC 13F-HR — quarter-end institutional holdings",
            "funds": rows}


# --- cross-fund overlap ------------------------------------------------------

_olap_lock = threading.Lock()
_olap = None               # built snapshot (dict) or None
_olap_scan = threading.Lock()


_NAME_STOP = {"INC", "INCORPORATED", "CORP", "CORPORATION", "LTD", "LIMITED", "PLC",
              "CO", "COMPANY", "COS", "LP", "LLC", "COM", "NEW", "CL", "CLASS", "ADR",
              "SPONSORED", "DEPOSITARY", "SHARES", "ORD", "SHS", "THE"}
_ABBR = {"FINL": "FINANCIAL", "MFG": "MANUFACTURING", "PHARM": "PHARMACEUTICALS",
         "TECH": "TECHNOLOGY", "TECHN": "TECHNOLOGIES", "COMMS": "COMMUNICATIONS",
         "INTL": "INTERNATIONAL", "HLDGS": "HOLDINGS", "ENRGY": "ENERGY"}

def _norm_name(s):
    toks = re.sub(r"[^A-Z0-9 ]", " ", (s or "").upper()).split()
    out = []
    for t in toks:
        if t in _NAME_STOP:
            continue
        out.append(_ABBR.get(t, t))
    return " ".join(out)

_name_index = None          # normalized issuer title -> ticker (SEC master)
_prefix_index = None        # first-6-chars -> [(normalized, ticker)]

def _name_ticker_index():
    global _name_index, _prefix_index
    if _name_index is not None:
        return _name_index, _prefix_index
    try:
        import live as _l
        master = _l._sec_master()
    except Exception:
        return {}, {}
    idx, pre = {}, {}
    for tkr, v in master.items():
        n = _norm_name(v.get("title") or "")
        if not n:
            continue
        if n not in idx:                    # first ticker wins on collisions
            idx[n] = tkr
        pre.setdefault(n[:6], []).append((n, tkr))
    _name_index, _prefix_index = idx, pre
    return _name_index, _prefix_index

def _resolve_issuer(issuer):
    """Exact normalized match, then prefix match (13F truncates long issuer
    names to ~28 chars: 'TAIWAN SEMICONDUCTOR MANUFAC')."""
    idx, pre = _name_ticker_index()
    n = _norm_name(issuer)
    if not n:
        return None
    if n in idx:
        return idx[n]
    if len(n) >= 10:
        for cand, tkr in pre.get(n[:6], []):
            if cand.startswith(n) or n.startswith(cand):
                return tkr
        for cand, tkr in pre.get(n[:5], []):
            if cand.startswith(n) or n.startswith(cand):
                return tkr
    return None


def build_overlap():
    """Which stocks do the whale funds hold IN COMMON?

    13F info tables name issuers but carry no ticker, so positions are keyed
    by normalized issuer name matched against the SEC ticker master; names
    that match nothing stay keyed by name with no ticker (shown, not charted)."""
    global _olap
    if not _olap_scan.acquire(False):
        return
    try:
        holders = {}
        used = 0
        matched = 0
        for key, cik, name in WHALE_FUNDS:
            try:
                filings = _thirteenfs(cik)
                if not filings:
                    continue
                pos = _positions(cik, filings[0][0])
            except Exception:
                continue
            if not pos:
                continue
            used += 1
            for p in pos.values():
                t = _resolve_issuer(p.get("issuer"))
                key_name = _norm_name(p.get("issuer")) or (t or "")
                if not key_name:
                    continue
                h = holders.get(key_name)
                if h is None:
                    holders[key_name] = h = {"issuer": p["issuer"], "ticker": t,
                                             "funds": {}, "value": 0.0}
                    if t:
                        matched += 1
                elif t and not h["ticker"]:
                    h["ticker"] = t
                    matched += 1
                h["funds"][key] = round(p["value"])
                h["value"] += p["value"]
        rows = [{"ticker": v["ticker"], "issuer": v["issuer"], "n": len(v["funds"]),
                 "funds": sorted(v["funds"].keys()),
                 "value": round(v["value"])}
                for v in holders.values()]
        rows.sort(key=lambda r: (-r["n"], -r["value"]))
        snap = {"source": "live",
                "note": ("COMMON HOLDINGS ACROSS TRACKED WHALE FUNDS — EACH FUND'S "
                         "LATEST 13F QUARTER, SO PERIODS CAN DIFFER"),
                "updated": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "funds_scanned": len(WHALE_FUNDS), "funds_used": used,
                "matched": matched,
                "stocks": len(rows), "rows": rows}
        with _olap_lock:
            _olap = snap
    finally:
        _olap_scan.release()


def start_refresher(interval=12 * 3600):
    def loop():
        while True:
            try:
                build_overlap()
            except Exception:
                pass
            time.sleep(interval)
    threading.Thread(target=loop, daemon=True).start()


def overlap_snapshot(limit=300):
    with _olap_lock:
        snap = _olap
    if not snap:
        return {"source": "live", "scanning": True, "rows": [],
                "note": "FIRST OVERLAP BUILD IN PROGRESS — RETRY IN A MINUTE"}
    return {**snap, "scanning": False, "rows": snap["rows"][:limit]}

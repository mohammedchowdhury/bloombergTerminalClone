"""Congressional trades — live STOCK Act Periodic Transaction Reports (PTRs).

Parses the U.S. House Clerk's official PTR filings (public_disc PDFs) for a
tracked list of members. This is the freshest public record of what Congress
buys and sells: members must file within 30-45 days of the trade, and new
reports land on the Clerk's site continuously. The Senate's eFD system is
behind CAC sign-in, so this feed is House-only — stated honestly everywhere.

No invented data: member names, districts, assets, tickers, transaction
types, dates and amount ranges are read from the filings themselves. PDFs
are parsed with pypdf (pure-python, present on this machine) with a
pdftotext fallback; anything unparseable is skipped, never guessed.
"""
import io
import json
import re
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from datetime import date, datetime

try:
    import pypdf
except ImportError:                                    # parse degrades, server lives
    pypdf = None

import live as _lw

_UA = {"User-Agent": _lw.SEC_UA["User-Agent"],
       "X-Requested-With": "XMLHttpRequest",
       "Accept": "text/html, */*; q=0.01"}
_BASE = "https://disclosures-clerk.house.gov"

# House members tracked for the feed — each verified live against the Clerk
# search (has PTR filings in 2025-2026). LastName keys match Clerk search.
TRACKED = ["Pelosi", "Greene", "Khanna", "McCaul", "Gottheimer", "Wasserman Schultz",
           "Beyer", "Moore", "Lee", "Sherman", "Suozzi", "Sessions", "Carter",
           "Pingree", "Mann", "Williams", "Crenshaw", "Jacobs", "Lofgren",
           "Matsui", "Norcross", "Raskin"]
YEARS = (date.today().year, date.today().year - 1)

_list_cache = {}          # (lastname, year) -> (ts, filings)
_pdf_cache = {}           # pdf_id -> text            (filings are immutable)
_lock = threading.Lock()
_snapshot = {"updated": None, "scanning": False, "trades": []}
_scan_lock = threading.Lock()
_LIST_TTL = 6 * 3600


def _get(url, timeout=20, raw=False):
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read(30_000_000)
    return body if raw else body.decode(errors="replace")


def _search(lastname, year):
    """Clerk PTR search rows: [{member, office, year, kind, pdf_id, url}]."""
    now = time.time()
    key = (lastname, year)
    with _lock:
        hit = _list_cache.get(key)
        if hit and now - hit[0] < _LIST_TTL:
            return hit[1]
    data = urllib.parse.urlencode({"LastName": lastname, "FilingYear": str(year),
                                   "State": "", "District": ""}).encode()
    req = urllib.request.Request(
        f"{_BASE}/FinancialDisclosure/ViewMemberSearchResult", headers=_UA, data=data)
    with urllib.request.urlopen(req, timeout=20) as r:
        b = r.read(30_000_000).decode(errors="replace")
    out = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", b, re.S):
        cells = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", c)).strip()
                 for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S)]
        link = re.search(r'href="([^"]*ptr-pdfs[^"]*\.pdf)"', row, re.I)
        if len(cells) >= 4 and link:
            pdf_id = link.group(1).rstrip("/").rsplit("/", 1)[-1].split(".")[0]
            out.append({"member": cells[0], "office": cells[1], "year": year,
                        "kind": cells[3], "pdf_id": pdf_id,
                        "url": f"{_BASE}/{link.group(1).lstrip('/')}"})
    with _lock:
        _list_cache[key] = (now, out)
    return out


def _pdf_text(url):
    """Extracted text of a PTR PDF, cached forever (filings never change)."""
    with _lock:
        hit = _pdf_cache.get(url)
    if hit is not None:
        return hit
    raw = _get(url, timeout=30, raw=True)
    text = ""
    if pypdf is not None:
        try:
            reader = pypdf.PdfReader(io.BytesIO(raw))
            text = "\n".join((p.extract_text() or "") for p in reader.pages)
        except Exception:
            text = ""
    if not text:                                       # pdftotext fallback
        try:
            proc = subprocess.run(["pdftotext", "-layout", "-", "-"],
                                  input=raw, capture_output=True, timeout=30)
            if proc.returncode == 0:
                text = proc.stdout.decode(errors="replace")
        except Exception:
            text = ""
    text = text.replace("\x00", " ")                   # pypdf emits NULs for gaps
    with _lock:
        _pdf_cache[url] = text
    return text


# --- PTR text parsing -------------------------------------------------------

_TX_RE = re.compile(
    r"^([PSE])\s*(\d{2}/\d{2}/\d{4})\s*(\d{2}/\d{2}/\d{4})?\s*>?\s*\$?\s*([\d,]+)"
    r"(?:\s*-\s*\$?\s*([\d,]+))?")
_TX_RE_ANY = re.compile(_TX_RE.pattern[1:])            # unanchored: glued rows
_ASSET_RE = re.compile(
    r"^(?:(?:SP|JC|DC|SC|PR|JT|C|F|S)\s+|O\s*[:#]\s+)*"
    r"(.+?)\s*(?:\(([A-Z]{1,5}(?:\.[A-Z])?)\)\s*)?\[([A-Z]{2})\]\s*$")
_DESC_RE = re.compile(r"^D\s*:\s*(.*)")
_SIGNED_RE = re.compile(r"Digitally Signed:\s*(.+?)\s*,\s*(\d{2}/\d{2}/\d{4})")
_NOISE = ("ID Owner Asset", "Amount Cap.", "Gains >", "$200?",
          "* For the complete list", "Clerk of the House", "I CERTIFY",
          "asset-type-codes", "Status:", "State/District")
_TXNAME = {"P": "BUY", "S": "SELL", "E": "EXCHANGE"}
_SKIP_RE = re.compile(r"^(?:F\s+S\s*:|:\s*New\b|(?:[A-Z]\s+){0,3}[A-Z]$)")


def _mdY(s):
    return datetime.strptime(s, "%m/%d/%Y").date()


def _date_pair(first, second=None):
    """(tx date, notification date) — the PDFs often glue both dates together."""
    try:
        if second:
            return _mdY(first[:10]), _mdY(second[:10])
        digits = first.replace("/", "")
        if len(digits) >= 16:                          # MMDDYYYY MMDDYYYY glued
            return (datetime.strptime(digits[:8], "%m%d%Y").date(),
                    datetime.strptime(digits[8:16], "%m%d%Y").date())
        d = _mdY(first[:10])
        return d, d
    except ValueError:
        return None, None


def parse_ptr(text):
    """Transactions + filing meta from one PTR's text. [] when unparseable.

    Layout per row (pypdf): one to three asset-name lines, then the
    transaction line 'P 07/24/202607/24/2026$1,000,001 - $5,000,000',
    then optional 'D: description'. Unknown shapes are skipped, never
    guessed at."""
    trades = []
    filed = None
    signer = None
    pending = []                                       # asset-name lines
    cur_ok = False                                     # last block parsed cleanly?
    text = text.replace("\x00", " ")                   # pypdf gap artifacts
    m = _SIGNED_RE.search(text)
    if m:
        signer = m.group(1).strip()
        try:
            filed = _mdY(m.group(2))
        except ValueError:
            filed = None

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for i, s in enumerate(lines):
        if any(k in s for k in _NOISE) or s.startswith("Filing ID") or _SKIP_RE.match(s):
            pending = []                               # page furniture ends a block
            continue
        txm = _TX_RE.match(s)
        if txm and not txm.group(5) and s.endswith("-") and i + 1 < len(lines):
            s2 = s + " " + lines[i + 1].lstrip("$ ")   # '$1,000,001 -' / '$5,000,000'
            txm2 = _TX_RE.match(s2)
            if txm2 and txm2.group(5):
                s, txm = s2, txm2
        txm = _TX_RE.match(s)
        glued = None
        if not txm:                                    # short rows: 'ASSET [AB] P 07/27/...'
            glued = _TX_RE_ANY.search(s)
            if glued and glued.start() == 0:
                glued = None
        if txm or glued:
            head = s[:glued.start()] if glued else ""
            parts = pending + ([head] if head.strip() else [])
            # asset lines start uppercase (owner code/issuer) or with the
            # ticker line '(TICKER) [ST]'; wrapped desc fragments don't
            parts = [ln for ln in parts if ln[:1].isupper() or ln[:1] == "("]
            joined = re.sub(r"\s+", " ", " ".join(parts)).strip()
            pending = []
            am = _ASSET_RE.match(joined)
            tdate, ndate = _date_pair((txm or glued).group(2), (txm or glued).group(3))
            if am and tdate:
                g = txm or glued
                lo = int(g.group(4).replace(",", ""))
                hi = int(g.group(5).replace(",", "")) if g.group(5) else lo
                trades.append({"asset": am.group(1).strip(),
                               "ticker": am.group(2) or None,
                               "atype": am.group(3),
                               "txtype": _TXNAME.get(g.group(1), g.group(1)),
                               "tx_date": tdate, "notif_date": ndate,
                               "amount_min": lo, "amount_max": hi, "desc": ""})
                cur_ok = True
            else:
                cur_ok = False                         # block skipped: its desc is not ours
            continue
        dm = _DESC_RE.match(s)
        if dm:
            if trades and cur_ok:
                trades[-1]["desc"] = (trades[-1]["desc"] + " " + dm.group(1)).strip()
            continue
        pending.append(s)
    return [{"asset": t["asset"], "ticker": t["ticker"], "atype": t["atype"],
             "txtype": t["txtype"], "tx_date": t["tx_date"],
             "notif_date": t["notif_date"], "amount_min": t["amount_min"],
             "amount_max": t["amount_max"], "desc": t["desc"],
             "filed": filed, "member": signer}
            for t in trades if t["atype"] in ("ST", "OP")]


# --- feed + aggregations ----------------------------------------------------

def _scan_once():
    """Full pass: every tracked member × year → new PDFs parsed into trades."""
    global _snapshot
    if not _scan_lock.acquire(False):
        return
    try:
        _snapshot = dict(_snapshot, scanning=True)
        seen = set()
        trades = []
        for lastname in TRACKED:
            for year in YEARS:
                try:
                    filings = _search(lastname, year)
                except Exception:
                    continue
                for f in filings:
                    if f["pdf_id"] in seen:
                        continue
                    seen.add(f["pdf_id"])
                    text = _pdf_text(f["url"])
                    if not text:
                        continue
                    for t in parse_ptr(text):
                        trades.append(dict(
                            t, member=t.get("member") or f["member"],
                            office=f["office"], filing_id=f["pdf_id"], pdf_url=f["url"]))
        trades.sort(key=lambda t: (t.get("filed") or date(1970, 1, 1),
                                   t["notif_date"]), reverse=True)
        _snapshot = {"updated": datetime.now(), "scanning": False, "trades": trades}
    finally:
        _scan_lock.release()
        _snapshot = dict(_snapshot, scanning=False)


def start_refresher(interval=1800):
    """Kick an immediate scan, then re-scan every `interval` seconds."""
    def loop():
        while True:
            try:
                _scan_once()
            except Exception:
                pass
            time.sleep(interval)
    threading.Thread(target=loop, daemon=True).start()


def _mid(t):
    return (t["amount_min"] + t["amount_max"]) / 2


def _json_trade(t):
    out = dict(t)
    for k in ("tx_date", "notif_date", "filed"):
        v = out.get(k)
        out[k] = v.isoformat() if hasattr(v, "isoformat") else v
    return out


def snapshot(who=None, limit=200):
    with _lock:
        trades = list(_snapshot["trades"])
    if who:
        w = who.strip().upper()
        trades = [t for t in trades if w in (t.get("member") or "").upper()]
    return {"source": "live",
            "note": ("OFFICIAL HOUSE CLERK PTRs — STOCK ACT DISCLOSURES, FILED 30-45 DAYS "
                     "AFTER THE TRADE; HOUSE ONLY (SENATE eFD IS BEHIND SIGN-IN)"),
            "updated": (_snapshot["updated"].strftime("%Y-%m-%d %H:%M")
                        if _snapshot["updated"] else None),
            "scanning": _snapshot["scanning"],
            "tracked": len(TRACKED),
            "count": len(trades),
            "trades": [_json_trade(t) for t in trades[:limit]]}


def top(days=90):
    """Most-bought leaderboard: buy clusters by ticker over the window."""
    cutoff = date.today().toordinal() - int(days)
    agg = {}
    with _lock:
        trades = list(_snapshot["trades"])
    for t in trades:
        d = t.get("tx_date")
        if not d or d.toordinal() < cutoff or not t.get("ticker"):
            continue
        a = agg.setdefault(t["ticker"], {"ticker": t["ticker"], "asset": t["asset"],
                                         "buyers": set(), "buys": 0, "sells": 0,
                                         "buy_mid": 0.0, "last_buy": None})
        a["buys" if t["txtype"] == "BUY" else "sells"] += 1
        if t["txtype"] == "BUY":
            a["buyers"].add(t.get("member") or "")
            a["buy_mid"] += _mid(t)
            if a["last_buy"] is None or d > a["last_buy"]:
                a["last_buy"] = d
    rows = []
    for a in agg.values():
        a["buyers"] = len(a["buyers"])
        a["net"] = a["buys"] - a["sells"]
        a["last_buy"] = a["last_buy"].isoformat() if a["last_buy"] else None
        rows.append(a)
    rows.sort(key=lambda r: (-r["buyers"], -r["buy_mid"]))
    return {"source": "live", "days": days, "rows": rows}

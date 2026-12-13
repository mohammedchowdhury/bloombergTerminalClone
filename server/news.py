#!/usr/bin/env python3
"""
Simulated financial newswire. Generates a rolling backlog of headlines with
staggered timestamps, then produces new items on a live cadence. Article
bodies are stitched from templates seeded per story id so they are stable.
"""

import random
import time
import zlib

_UP = ["rally", "climb", "advance", "surge", "gain", "jump", "extend the rally", "push higher"]
_DN = ["slip", "fall", "drop", "slide", "sink", "decline", "retreat", "pull back"]
_UP_S = ["rallies", "climbs", "advances", "surges", "gains", "jumps", "extends its rally", "pushes higher"]
_DN_S = ["slips", "falls", "drops", "slides", "sinks", "declines", "retreats", "pulls back"]
_SOURCES = ["RTR", "BBG", "WPD", "DJ", "FT", "NYP"]
_CATS = ["MKT", "EQ", "FX", "CMDTY", "RATES", "CRYPTO", "MACRO"]

_UP_CATALYSTS = [
    "analysts flag improving margins", "dip buyers return", "earnings beat expectations",
    "guidance was raised", "buyback announced", "short covering accelerates",
    "strong inflows into the sector", "the AI capex cycle remains intact",
    "options positioning flips bullish", "the group re-rates versus peers",
    "supply tightens into quarter end", "a large block trade crossed the tape",
]
_DN_CATALYSTS = [
    "profit taking sets in", "analysts flag stretched valuations",
    "a key support level breaks", "rotation out of megacaps accelerates",
    "guidance disappoints", "downgrade hits the sector",
    "macro data pressures risk appetite", "hedging activity picks up",
    "insider sales weigh on sentiment", "commodity costs squeeze margins",
]
_MACRO_HEADS = [
    "Fed's {who} says policy path stays data-dependent, {dir} rate-cut odds",
    "Treasury yields {dir} as traders trim {year} easing bets after {data} print",
    "Stock futures {dir} as investors brace for megacap earnings wave",
    "Dollar {dirs} against major peers as rate differentials widen",
    "ECB's {who} signals patience, says {dir} inflation risks are two-sided",
    "Oil {dirs} {pct}% as {catalyst}",
    "Gold {dirs} to {px} as real yields {dir2}",
    "Bitcoin {dirs} past ${level} as ETF flows {dir2}, volatility stays elevated",
    "Jobs report shows {n}k payrolls, unemployment at {ur}%",
    "CPI runs at {cpi}% y/y, core {cpi2}% — {dir2} initial knee-jerk in futures",
    "China's Politburo signals {dir2} support for property sector, iron ore {dir}",
    "BOJ holds rates, {who} signals {dir2} tolerance for yen weakness",
]
_EQ_HEADS = [
    "{NAME} shares {dir} {pct}% to {px} as {catalyst}",
    "{NAME} {dirs} after {catalyst}, volume {volpct}% above average",
    "{NAME} analysts split after {catalyst}; Street sees {dir2} risk",
    "{NAME} announces ${bb} billion {bbk} program, shares {dir}",
    "{NAME} results: revenue {rev}, EPS {eps}; {dir} in late trade",
    "{NAME} named top pick at {bank}, target raised to {px2}",
]
_IDX_HEADS = [
    "{NAME} {dirs} {pct}% as {catalyst}",
    "{NAME} extends its {dirword2} move; breadth {dir2} into the close",
    "{NAME} futures {dir} as {catalyst}",
    "{NAME} holds {px} as traders weigh the {data} print",
]
_FX_HEADS = [
    "{NAME} {dirs} {pct}% to {px} as the dollar {dir2} across the board",
    "{NAME} steadies near {px}; dealers report {dir2} flows",
    "{NAME} breaks {hlpx} as rate differentials {dir2}",
]
_CMD_HEADS = [
    "{NAME} {dirs} {pct}% to {px} on supply news",
    "{NAME} {dirs} toward {px}; inventories in focus",
    "{NAME} {dir} {pct}% as dollar {dir2}",
]
_RATE_HEADS = [
    "{NAME} {dirs} {bp}bp to {px} as traders reprice the {year} path",
    "{NAME} {dirs} {bp}bp; auction demand {dir2}",
    "{NAME} {dirs} {bp}bp after the {data} print",
]
_CRYPTO_HEADS = [
    "{NAME} {dirs} {pct}% to ${px} as ETF flows {dir2}",
    "{NAME} whipsaws around ${px}; funding rates {dir2}",
]

_BANKS = ["Morgan Stanley", "Goldman Sachs", "JPMorgan", "Citi", "UBS", "BofA", "Jefferies", "Barclays"]
_WHOS = ["Chair", "Vice Chair", "Governor", "President", "official"]
_DATA = ["jobs", "CPI", "PPI", "retail sales", "ISM", "JOLTS", "GDP"]
_BBK = ["buyback", "investment", "restructuring", "divestiture"]
_AMBI = ["Meridian Capital", "Beacon Rock Advisors", "Northgate Partners", "Halcyon AM", "Vireo Group", "Corner Bay Capital"]
_STRATS = ["Jane Ellery", "Marcus Chen", "Priya Natarajan", "Tom Okafor", "Elena Vasquez", "Sam Whitfield"]

_ARTICLE_A = [
    "{NAME} ({SYM}) traded {pct}% {dirword} at {px} in {session} trading on {exch}, with volume tracking {volpct}% of the 20-day average as the {sector} group {dirword2} {dirpct}%.",
    "{NAME} ({SYM}) was last seen {pct}% {dirword} at {px} on the {exch}, outpacing the broader tape as traders pointed to {catalyst}.",
    "{NAME} ({SYM}) last {dirword} {pct}% to {px} in {session} trade, after earlier touching an intraday {hl} of {hlpx}.",
]
_ARTICLE_B = [
    "The move comes as {catalyst}, according to traders who asked not to be named. Desk chatter suggests positioning was light into the print, amplifying the reaction.",
    "\"{q1},\" said {strat}, strategist at {ambi}. \"{q2}\"",
    "Order books showed {bidside} interest building near {sup}, with sellers reported into {res}. Dealers described flow as two-way but skewed {dirword2}.",
    "Derivatives flow was busy: {calls} calls traded against {puts} puts, pushing the 30-day implied volatility to {iv}%.",
]
_ARTICLE_MACRO_A = [
    "Equity futures {dirword2} and Treasury yields {dirs} {bp}bp as traders positioned ahead of the {data} print. Rate futures imply a {dir2} path into the {year} meetings, with the front end leading the repricing.",
    "The {data} print is the week's pivot: economists look for {n}k on payrolls with unemployment at {ur}%, though desk chatter suggests positioning is light into the number. The last CPI ran {cpi}% y/y, core {cpi2}%.",
    "Futures drifted {dirword2} in {session} trade as macro desks reported two-way flow. The dollar was {dir2} against major peers while short-end yields {dirs} a few basis points.",
]
_ARTICLE_MACRO_B = [
    "\"{q1},\" said {strat}, strategist at {ambi}. \"{q2}\"",
    "Rates desks noted {dirword2} pressure in the belly of the curve, describing flow as macro-driven rather than technical. Vol desks are marking 30-day implied variance around {iv}%.",
    "Cross-asset read-through: index-implied moves into the next data print sit near {imp}%, and options flow has skewed {dirword2} as hedging demand picks up.",
]
_ARTICLE_MACRO_C = [
    "For the Street, the focus shifts to the next {data} cycle and any follow-on commentary from {bank} economists; the {year} path stays data-dependent.",
    "The story is developing. Refresh for updates, and watch the front end for confirmation — breadth and duration will decide the next leg.",
    "{bank} strategists said the repricing \"looks tactical rather than thematic,\" keeping a neutral duration stance until the data confirms.",
]

_ARTICLE_C = [
    "For the {sector} sector, the read-through is mixed. Peers pared early {dirword2} moves as investors weighed the durability of the theme against a macro backdrop still hostage to rates.",
    "Looking ahead, the Street will watch the next data cycle and company guidance for confirmation. Options imply a {imp}% move either way by week-end.",
    "{bank} analysts said the move \"looks tactical rather than thematic,\" keeping a neutral stance on the {sector} complex.",
    "The story is developing. Refresh for updates, and monitor the tape for confirmation from related names.",
]

_session_words = ["morning", "midday", "afternoon", "late-day"]
_q_up = [
    "Positioning was clean, so the move has room to go",
    "This is a flows story more than a fundamentals story",
    "The market is repricing duration risk, full stop",
    "Systematic supply is fading and that helps the tape",
]
_q_dn = [
    "We'd fade strength here rather than chase the move",
    "Breadth is not confirming the index — that's the tell",
    "The AI trade needs new marginal buyers to go higher",
    "Seasonality and positioning argue for a pause",
]

_news = []          # oldest first (append order; latest() reverses the tail)
_next_id = 1
_by_sym = {}        # symbol -> set of ids currently in _news


def _ins_by_cat(rng, cat):
    import market_data as md
    pool = {
        "EQ": [s for s, i in md.UNIVERSE.items() if i.kind == "eq"],
        "MKT": [s for s, i in md.UNIVERSE.items() if i.kind == "idx"],
        "FX": [s for s, i in md.UNIVERSE.items() if i.kind == "fx"],
        "CMDTY": [s for s, i in md.UNIVERSE.items() if i.kind == "cmd"],
        "RATES": [s for s, i in md.UNIVERSE.items() if i.kind == "rate"],
        "CRYPTO": [s for s, i in md.UNIVERSE.items() if i.kind == "crypto"],
    }
    pick = rng.choice(pool.get(cat, pool["MKT"]))
    return md.UNIVERSE[pick]


def _fill(tpl, rng, ins):
    import market_data as md
    pct = ins.px / max(ins.prev_close, 1e-9) - 1
    up = pct >= 0
    d = {
        "NAME": ins.name, "SYM": ins.symbol, "px": f"{ins.px:,.{min(ins.dec,2)}f}",
        "px2": f"{ins.px * rng.uniform(1.05, 1.3):,.0f}",
        "pct": f"{abs(pct) * 100 + rng.uniform(0.1, 1.6):.1f}",
        "dir": rng.choice(_UP if up else _DN),
        "dirs": rng.choice(_UP_S if up else _DN_S),
        "dirword": "higher" if up else "lower",
        "dirword2": "up" if up else "down",
        "dirpct": f"{abs(pct) * 100:.1f}",
        "dir2": "firmer" if up else "softer",
        "hl": "high" if rng.random() < 0.5 else "low",
        "hlpx": f"{(ins.high if up else ins.low):,.{min(ins.dec,2)}f}",
        "catalyst": rng.choice(_UP_CATALYSTS if up else _DN_CATALYSTS),
        "who": rng.choice(_WHOS), "data": rng.choice(_DATA),
        "year": "2027", "bank": rng.choice(_BANKS),
        "bb": f"{rng.uniform(5, 60):.0f}", "bbk": rng.choice(_BBK),
        "rev": f"${rng.uniform(18, 96):.1f}B vs est ${rng.uniform(16, 92):.1f}B",
        "eps": f"${rng.uniform(0.4, 3.4):.2f} vs est ${rng.uniform(0.35, 3.2):.2f}",
        "n": f"{rng.randint(85, 240)}", "ur": f"{rng.uniform(3.9, 4.6):.1f}",
        "cpi": f"{rng.uniform(2.2, 3.4):.1f}", "cpi2": f"{rng.uniform(2.4, 3.5):.1f}",
        "level": f"{rng.choice([95, 100, 110, 115, 120, 125])},000",
        "volpct": f"{rng.randint(60, 240)}", "sup": f"{ins.low:,.{min(ins.dec,2)}f}",
        "res": f"{ins.high:,.{min(ins.dec,2)}f}", "si": f"{rng.uniform(1, 7):.1f}",
        "calls": f"{rng.randint(2, 40)}k", "puts": f"{rng.randint(2, 40)}k",
        "iv": f"{rng.uniform(18, 65):.0f}", "imp": f"{rng.uniform(2, 9):.1f}",
        "strat": rng.choice(_STRATS), "ambi": rng.choice(_AMBI),
        "q1": rng.choice(_q_up if up else _q_dn),
        "q2": rng.choice(["Stay nimble into the close.", "We like the risk/reward from here.",
                          "Watch the front end for confirmation.", "Breadth will decide the next leg.",
                          "Flows, not fundamentals, are driving this."]),
        "session": rng.choice(_session_words),
        "bidside": rng.choice(["heavy", "buy-side", "patient", "strong", "scale-up"]),
        "bp": f"{rng.uniform(2, 14):.0f}",
        "exch": ins.exch, "sector": ins.sector if ins.kind == "eq" else "market",
    }
    for k, v in d.items():
        tpl = tpl.replace("{" + k + "}", v)
    return tpl


def make_item(rng=None, ts=None, cat=None, sym_hint=None):
    global _next_id
    import market_data as md
    rng = rng or random.Random()
    with md._lock:
        if sym_hint and sym_hint in md.UNIVERSE:
            ins = md.UNIVERSE[sym_hint]
            cat = "EQ" if ins.kind == "eq" else {"idx": "MKT", "fx": "FX", "cmd": "CMDTY",
                                                 "rate": "RATES", "crypto": "CRYPTO"}.get(ins.kind, "MKT")
        else:
            cat = cat or rng.choice(["MKT", "EQ", "EQ", "EQ", "FX", "CMDTY", "RATES", "CRYPTO", "MACRO"])
            ins = _ins_by_cat(rng, "EQ" if cat == "MACRO" else cat)
        if cat == "MACRO":
            head = rng.choice(_MACRO_HEADS)
            body = "\n\n".join(_fill(rng.choice(pool), rng, ins)
                               for pool in (_ARTICLE_MACRO_A, _ARTICLE_MACRO_B, _ARTICLE_MACRO_C))
        else:
            pools = {"eq": _EQ_HEADS, "idx": _IDX_HEADS, "fx": _FX_HEADS,
                     "cmd": _CMD_HEADS, "rate": _RATE_HEADS, "crypto": _CRYPTO_HEADS}
            head = rng.choice(pools.get(ins.kind, _IDX_HEADS))
            body = "\n\n".join(_fill(rng.choice(pool), rng, ins)
                               for pool in (_ARTICLE_A, _ARTICLE_B, _ARTICLE_C))
        headline = _fill(head, rng, ins)
        item = {
            "id": _next_id, "ts": int(ts or time.time()), "source": rng.choice(_SOURCES),
            "category": cat, "headline": headline, "body": body,
            "symbols": [] if cat == "MACRO" else
            [ins.symbol] if ins.kind in ("eq", "idx", "fx", "cmd", "crypto") else [],
        }
        _next_id += 1
    _news.append(item)
    if len(_news) > 400:
        evicted = _news.pop(0)             # drop the OLDEST — the tail is the newest
        for s in evicted["symbols"]:
            ids = _by_sym.get(s)
            if ids is not None:
                ids.discard(evicted["id"])
                if not ids:
                    _by_sym.pop(s, None)
    for s in item["symbols"]:
        _by_sym.setdefault(s, set()).add(item["id"])
    return item


def seed():
    """Build the initial backlog: ~70 stories across the past 6 hours."""
    rng = random.Random(2026)
    now = time.time()
    t = now - 6 * 3600
    while t < now - 90:
        t += rng.uniform(120, 420)
        make_item(rng=rng, ts=min(t, now - 60))


def latest(limit=80, sym=None):
    if sym:
        ids = _by_sym.get(sym, ())
        items = [i for i in _news if i["id"] in ids]
    else:
        items = _news
    return list(reversed(items[-limit:]))


def poll_new(rng=None):
    """Called by the server loop every ~30s to generate a fresh story."""
    rng = rng or random.Random()
    if rng.random() < 0.75:
        return make_item(rng=rng)
    return None

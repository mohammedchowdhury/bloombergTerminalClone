"""Simulated economic calendar: a rolling schedule of data releases.

The schedule is generated deterministically per calendar day (seeded by the
date) so it is stable across restarts. When `update()` sees the clock pass an
event's release time it fills in an "actual" and returns the newly released
events so the server can nudge sim volatility and print a headline.
"""

import random
import threading
import time
import zlib
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
_lock = threading.Lock()

# (time ET, name, importance, kind) — kind drives consensus ranges below
_TEMPLATES = [
    ("08:30", "Nonfarm Payrolls", "HIGH", "n"),
    ("08:30", "CPI y/y", "HIGH", "cpi"),
    ("08:30", "Initial Jobless Claims", "MED", "claims"),
    ("08:30", "Retail Sales m/m", "MED", "retail"),
    ("08:30", "PPI y/y", "LOW", "ppi"),
    ("09:45", "S&P Global US PMI", "LOW", "pmi"),
    ("10:00", "ISM Manufacturing Index", "HIGH", "ism"),
    ("10:00", "U. of Michigan Sentiment", "MED", "umich"),
    ("10:00", "Existing Home Sales", "LOW", "homes"),
    ("14:00", "FOMC Rate Decision (upper bound)", "HIGH", "fed"),
    ("14:00", "Treasury Budget", "LOW", "budget"),
    ("16:00", "Consumer Credit", "LOW", "credit"),
]

# kind -> (survey lo, hi, decimals, unit)
_RANGES = {
    "n":      (90, 240, 0, "k"),
    "cpi":    (2.1, 3.6, 1, "%"),
    "claims": (205, 265, 0, "k"),
    "retail": (0.05, 0.9, 1, "%"),
    "ppi":    (1.8, 3.4, 1, "%"),
    "pmi":    (48.0, 54.5, 1, ""),
    "ism":    (47.5, 54.0, 1, ""),
    "umich":  (58.0, 74.0, 1, ""),
    "homes":  (3.8, 5.2, 2, "m"),
    "fed":    (3.25, 4.25, 2, "%"),
    "budget": (120, 280, 0, "b"),
    "credit": (8.0, 22.0, 1, "b"),
}

_KIND_BY_NAME = {name: kind for _, name, _, kind in _TEMPLATES}

_EVENTS = {}          # id -> event dict
_WINDOW = None        # (first_day, last_day) currently generated


def _epoch_of(d, hm):
    h, m = int(hm[:2]), int(hm[3:])
    return int(datetime(d.year, d.month, d.day, h, m, tzinfo=ET).timestamp())


def _make_event(d, hm, name, imp, kind, rng, released):
    lo, hi, dec, unit = _RANGES[kind]
    true_v = rng.uniform(lo, hi)

    def draw(spread=0.05):
        return round(max(true_v * (1 + rng.gauss(0, spread)), 0), dec)

    ev = {
        "id": f"{d.isoformat()}|{name}", "day": d.isoformat(), "time": hm,
        "name": name, "imp": imp, "unit": unit,
        "survey": draw(0.03), "previous": draw(0.04),
        "actual": draw(0.05) if released else None,
        "epoch": _epoch_of(d, hm),
    }
    return ev


def _ensure_window():
    """Generate events for yesterday..today+4 once per day."""
    global _WINDOW
    today = date.today()
    first, last = today - timedelta(days=1), today + timedelta(days=4)
    if _WINDOW == (first, last):
        return
    now = time.time()
    with _lock:
        for off in range(-1, 5):
            d = today + timedelta(days=off)
            rng = random.Random(d.toordinal() * 7 + 11)
            picks = rng.sample(_TEMPLATES, rng.randint(3, 5))
            for hm, name, imp, kind in sorted(picks):
                out_already = d < today or now > _epoch_of(d, hm)
                _EVENTS[f"{d.isoformat()}|{name}"] = _make_event(d, hm, name, imp, kind, rng, out_already)
        # prune days that fell out of the window — the dict must not grow forever
        for eid in [k for k in _EVENTS if k.split("|")[0] < first.isoformat()]:
            _EVENTS.pop(eid, None)
        _WINDOW = (first, last)


def schedule():
    """All events in the window, soonest first."""
    _ensure_window()
    now = time.time()
    out = []
    with _lock:
        snapshot = list(_EVENTS.values())
    for ev in sorted(snapshot, key=lambda e: e["epoch"]):
        e = dict(ev)
        e["status"] = "released" if (e["actual"] is not None or e["epoch"] < now - 90) else "upcoming"
        out.append(e)
    return out


def update():
    """Fill actuals for events whose release time just passed. Returns fresh ones."""
    _ensure_window()
    now = time.time()
    fresh = []
    with _lock:
        for ev in list(_EVENTS.values()):
            if ev["actual"] is None and ev["epoch"] <= now:
                lo, hi, dec, unit = _RANGES[_KIND_BY_NAME[ev["name"]]]
                base = ev["survey"] or (lo + hi) / 2
                spread = (zlib.crc32(ev["id"].encode()) % 1000 / 1000 - 0.5) * 0.16
                ev["actual"] = round(max(base * (1 + spread), 0), dec)
                ev["released_epoch"] = int(now)
                fresh.append(ev)
    return fresh

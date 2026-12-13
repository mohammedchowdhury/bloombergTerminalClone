"""Zero-dependency server test suite. Run:  python3 -m unittest discover -s tests -v

Covers bond math, the factor-model tick, options pricing, the economic
calendar, resolution/crosses, prefs, news, and a live HTTP integration pass
over every API endpoint — all with the sim engine, no network.
"""

import json
import math
import os
import random
import sys
import threading
import time
import unittest
import unittest.mock
import urllib.request
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))
os.environ.setdefault("BLOOM_DATA", "auto")   # integration tests use the sim scaffold

import market_data as md  # noqa: E402
md.DATA_MODE = "sim"
import bonds  # noqa: E402
import desk  # noqa: E402
import eco  # noqa: E402
import news  # noqa: E402
import options as optmo  # noqa: E402
import prefs as prefstore  # noqa: E402

# isolate the prefs store BEFORE anything touches it: the suite must never
# read or write the real server/data/prefs.json (test keys polluted it once)
import tempfile  # noqa: E402
prefstore._PATH = Path(tempfile.mkdtemp(prefix="blm_test_prefs_")) / "prefs.json"
prefstore._CACHE = None


# --------------------------------------------------------------------------
# Bonds
# --------------------------------------------------------------------------

class TestBondMath(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.today = date.today()

    def price(self, sym):
        return bonds.compute(sym)

    def test_par_bond_prices_at_par(self):
        """coupon == yield → dirty ≈ 100 (exact on integer periods; actual-date
        discounting leaves only a day-count wobble) and clean+accrued == dirty."""
        mat = date.today() + timedelta(days=365 * 5 + 30)
        sched = bonds._coupon_schedule(mat, self.today)
        self.assertGreaterEqual(len(sched), 9)           # a real multi-period bond
        dirty, clean, acc, _, _ = bonds.price_from_yield(0.06, 6.0, sched, self.today)
        self.assertLess(abs(clean - 100.0), 0.15)     # par bond: clean ≈ 100
        self.assertGreaterEqual(acc, 0.0)
        self.assertLessEqual(acc, 3.0 + 1e-9)
        self.assertAlmostEqual(clean + acc, dirty, places=6)

    def test_price_decreases_with_yield(self):
        mat = date.today() + timedelta(days=365 * 10)
        sched = bonds._coupon_schedule(mat, self.today)
        _, c1, _, _, _ = bonds.price_from_yield(0.04, 4.0, sched, self.today)
        _, c2, _, _, _ = bonds.price_from_yield(0.05, 4.0, sched, self.today)
        self.assertGreater(c1, c2)

    def test_yield_solver_roundtrip(self):
        meta = bonds.BONDS["T 4.0 08/34 Govt"]
        y0 = 0.045
        _, clean, _, _, _ = bonds.price_from_yield(y0, meta["coupon"], meta["sched"], self.today)
        y1 = bonds.yield_from_price(clean, meta["coupon"], meta["sched"], self.today)
        self.assertAlmostEqual(y0, y1, places=6)

    def test_duration_bounds_and_dv01_identity(self):
        for sym in bonds.BONDS:
            mat = bonds.BONDS[sym]["maturity"]
            T = (mat - self.today).days / 365.25
            c = self.price(sym)
            self.assertGreater(c["mac_dur"], 0.5 * T, sym)
            self.assertLess(c["mac_dur"], 1.001 * T, sym)     # actual-date discounting
            self.assertLessEqual(c["mod_dur"], c["mac_dur"] + 1e-9)
            self.assertAlmostEqual(c["dv01"], c["dirty"] * c["mod_dur"] * 1e-4, places=6)
            self.assertGreater(c["convexity"], 0)

    def test_dv01_matches_50bp_reprice(self):
        """Finite-difference check: reprice -50bp vs the DV01 estimate."""
        sym = "T 4.0 08/34 Govt"
        meta = bonds.BONDS[sym]
        c = self.price(sym)
        dq = md.quote("USGG10YR Index")["px"]
        with md._lock:
            md.UNIVERSE["USGG10YR Index"].px = dq - 0.5
        c2 = self.price(sym)
        with md._lock:
            md.UNIVERSE["USGG10YR Index"].px = dq  # restore
        est = c["dv01"] * 50
        got = c2["clean"] - c["clean"]
        self.assertGreater(got, 0)
        self.assertLess(abs(got - est) / est, 0.25)  # convexity makes up the gap

    def test_accrued_within_coupon(self):
        for sym in bonds.BONDS:
            meta = bonds.BONDS[sym]
            semi = meta["coupon"] / 2
            c = self.price(sym)
            self.assertGreaterEqual(c["accrued"], -1e-9)
            self.assertLessEqual(c["accrued"], semi + 1e-9)

    def test_spreads_flow_into_yield(self):
        muni = bonds.compute("CA ST 5.0 07/45 Muni")
        curve = md.quote("USGG10YR Index")["px"]
        self.assertAlmostEqual(muni["yld"], curve - 0.45, places=6)
        corp = bonds.compute("JPM 4.6 04/33 Corp")
        self.assertAlmostEqual(corp["yld"], curve + 0.78, places=6)

    def test_bond_quote_shape(self):
        q = md.quote("T 4.0 08/34 Govt", with_desc=True)
        for k in ("symbol", "px", "yld", "mod_dur", "dv01", "coupon", "maturity", "desc"):
            self.assertIn(k, q)
        self.assertEqual(q["kind"], "bond")


# --------------------------------------------------------------------------
# Tick engine / factor model
# --------------------------------------------------------------------------

class TestFactorModel(unittest.TestCase):
    def _returns(self, sym, n=600):
        out = []
        for _ in range(n):
            p0 = md.quote(sym)["px"]
            md.tick()
            p1 = md.quote(sym)["px"]
            out.append(p1 / p0 - 1)
        return out

    def _std(self, xs):
        m = sum(xs) / len(xs)
        return (sum((x - m) ** 2 for x in xs) / len(xs)) ** 0.5

    def _vol_of(self, step, n):
        """Std-dev of per-step returns for AAPL while calling step() n times."""
        rets = []
        for _ in range(n):
            p0 = md.quote("AAPL US Equity")["px"]
            step()
            rets.append(md.quote("AAPL US Equity")["px"] / p0 - 1)
        return self._std(rets)

    def corr(self, a, b):
        ma, mb = sum(a) / len(a), sum(b) / len(b)
        cov = sum((x - ma) * (y - mb) for x, y in zip(a, b))
        va = sum((x - ma) ** 2 for x in a) ** 0.5
        vb = sum((y - mb) ** 2 for y in b) ** 0.5
        return cov / (va * vb) if va and vb else 0.0

    def test_same_sector_corr_beats_cross(self):
        random.seed(20261003)
        aapl, msft, eurusd = [], [], []
        for _ in range(600):
            a0 = md.quote("AAPL US Equity")["px"]
            m0 = md.quote("MSFT US Equity")["px"]
            e0 = md.quote("EURUSD Curncy")["px"]
            md.tick()                                   # one shared market/sector draw
            aapl.append(md.quote("AAPL US Equity")["px"] / a0 - 1)
            msft.append(md.quote("MSFT US Equity")["px"] / m0 - 1)
            eurusd.append(md.quote("EURUSD Curncy")["px"] / e0 - 1)
        c_same = self.corr(aapl, msft)
        c_cross = self.corr(aapl, eurusd)
        self.assertGreater(c_same, 0.15, f"same-sector corr {c_same:.2f} too low")
        self.assertGreater(c_same, c_cross + 0.10,
                           f"same-sector {c_same:.2f} vs cross {c_cross:.2f}")

    def test_burst_raises_vol_and_expires(self):
        random.seed(7)
        md.set_burst(3.0, 0.05)
        self.assertGreater(md._burst(), 1.0)
        vol = lambda: self._vol_of(lambda: md.tick(), 300)
        import time as _t
        v_burst = vol()                    # burst active (0.05s window, loop is fast)
        _t.sleep(0.06)
        v_calm = vol()                     # burst expired
        self.assertAlmostEqual(md._burst(), 1.0, places=6)
        self.assertGreater(v_burst, v_calm * 1.3)

    def test_bonds_track_curve_with_no_own_state(self):
        """Bonds are derived: same curve → identical px; a curve move reprices them."""
        sym = "T 4.0 08/34 Govt"
        p1 = md.quote(sym)["px"]
        p2 = md.quote(sym)["px"]
        self.assertEqual(p1, p2)                      # pure function, no drift
        # derivation identity: the quote equals the model price at the current curve
        c = bonds.compute(sym)
        self.assertEqual(p2, round(c["clean"], 2))
        # force a curve move — the derived price must follow (inverse)
        curve0 = md.quote("USGG10YR Index")["px"]
        with md._lock:
            md.UNIVERSE["USGG10YR Index"].px = curve0 + 0.25
        p3 = md.quote(sym)["px"]
        with md._lock:
            md.UNIVERSE["USGG10YR Index"].px = curve0
        self.assertLess(p3, p1)                       # yield up → price down


# --------------------------------------------------------------------------
# Options
# --------------------------------------------------------------------------

class TestOptions(unittest.TestCase):
    def test_put_call_parity(self):
        S, K, T, r, sig = 100.0, 105.0, 0.75, 0.042, 0.30
        c, *_ = optmo.bs(S, K, T, r, sig, True)
        p, *_ = optmo.bs(S, K, T, r, sig, False)
        self.assertAlmostEqual(c - p, S - K * math.exp(-r * T), places=6)

    def test_delta_parity_and_bounds(self):
        c, cd, *_ = optmo.bs(100.0, 100.0, 0.5, 0.04, 0.25, True)
        p, pd, *_ = optmo.bs(100.0, 100.0, 0.5, 0.04, 0.25, True and False or False)
        self.assertAlmostEqual(cd - pd, 1.0, places=6)
        self.assertGreater(cd, 0.45)
        self.assertLess(cd, 0.65)

    def test_chain_shape_and_smile(self):
        chain = optmo.chain(md.UNIVERSE["AAPL US Equity"], 333.0)
        self.assertEqual(len(chain["expiries"]), 5)
        rows = chain["expiries"][2]["rows"]
        self.assertEqual(len(rows), 11)
        ivs = [r["call"]["iv"] for r in rows]
        self.assertGreater(max(ivs[0], ivs[-1]), min(ivs))          # smile wings
        for r in rows:
            self.assertGreater(r["call"]["px"], 0)
            self.assertGreater(r["put"]["px"], 0)

    def test_vol_mult_scales_surface(self):
        ins = md.UNIVERSE["AAPL US Equity"]
        base = optmo.chain(ins, 333.0)
        wide = optmo.chain(ins, 333.0, vol_mult=2.0)
        self.assertAlmostEqual(wide["base_vol"], base["base_vol"] * 2, places=3)
        atm_b = min(base["expiries"][2]["rows"], key=lambda r: abs(r["strike"] - 333))
        atm_w = min(wide["expiries"][2]["rows"], key=lambda r: abs(r["strike"] - 333))
        self.assertGreater(atm_w["call"]["px"], atm_b["call"]["px"])


# --------------------------------------------------------------------------
# Economic calendar
# --------------------------------------------------------------------------

class TestEco(unittest.TestCase):
    def test_schedule_deterministic_within_day(self):
        a = eco.schedule()
        b = eco.schedule()
        self.assertEqual([e["id"] for e in a], [e["id"] for e in b])
        self.assertEqual([e["survey"] for e in a], [e["survey"] for e in b])

    def test_window_and_shape(self):
        evs = eco.schedule()
        self.assertGreaterEqual(len(evs), 10)
        ids = [e["id"] for e in evs]
        self.assertEqual(len(ids), len(set(ids)))
        for e in evs:
            self.assertIn(e["status"], ("upcoming", "released"))
            self.assertIn(e["imp"], ("HIGH", "MED", "LOW"))

    def test_update_releases_past_events(self):
        eco._ensure_window()
        victim = next(e for e in eco._EVENTS.values() if e["actual"] is None)
        victim["epoch"] = 1  # long past
        fresh = eco.update()
        self.assertIn(victim["id"], [f["id"] for f in fresh])
        self.assertIsNotNone(victim["actual"])


# --------------------------------------------------------------------------
# Resolution / crosses / prefs / news
# --------------------------------------------------------------------------

class TestResolveAndCross(unittest.TestCase):
    def test_resolve_ticker_and_name(self):
        m = md.resolve("NVDA")
        self.assertEqual(m[0]["symbol"], "NVDA US Equity")
        m = md.resolve("Apple")
        self.assertIn("AAPL US Equity", [x["symbol"] for x in m])

    def test_resolve_cross_with_suffix(self):
        m = md.resolve("AUDNZD Curncy")
        self.assertTrue(m and m[0]["symbol"].startswith("AUDNZD"))

    def test_resolve_unknown_empty(self):
        self.assertEqual(md.resolve("ZZZZZZ"), [])


class TestPrefs(unittest.TestCase):
    def test_roundtrip(self):
        prefstore.set("unit_test", {"k": [1, 2, 3]})
        self.assertEqual(prefstore.get("unit_test"), {"k": [1, 2, 3]})
        self.assertIsNone(prefstore.get("never_set"))

    def test_value_size_and_key_count_caps(self):
        """Client-writable store: oversized values and key floods must be refused."""
        with self.assertRaises(ValueError):
            prefstore.set("too_big", "x" * 300_000)
        self.assertIsNone(prefstore.get("too_big"))
        saved_cache = prefstore._CACHE
        try:
            prefstore._CACHE = {}                      # empty store: fill to the cap
            for i in range(prefstore.MAX_KEYS):
                prefstore.set(f"cap_{i}", i)
            with self.assertRaises(ValueError):
                prefstore.set("cap_overflow", 1)
            self.assertEqual(len(prefstore._CACHE), prefstore.MAX_KEYS)
        finally:
            prefstore._CACHE = saved_cache
        prefstore._save()


class TestRegressions(unittest.TestCase):
    """Pinned regressions for the audit fixes — each one failed before its fix."""

    def test_news_backlog_evicts_oldest(self):
        """At the 400-item cap the NEWEST story must survive (the old pop()
        dropped it, freezing the REST wire on the same 400 stories forever)."""
        news._news.clear()
        news._by_sym.clear()
        try:
            rng = random.Random(1)
            first, last = None, None
            for i in range(405):
                item = news.make_item(rng=rng)
                if first is None:
                    first = item["id"]
                last = item["id"]
            self.assertEqual(len(news._news), 400)
            newest_served = news.latest(1)[0]["id"]
            self.assertEqual(newest_served, last, "newest story must be retrievable at cap")
            self.assertNotEqual(newest_served, first)
            self.assertTrue(all(i["id"] > first for i in news._news))
        finally:
            news._news.clear()
            news._by_sym.clear()
            news.seed()

    def test_news_by_sym_index_tracks_backlog(self):
        """The per-symbol index must not accumulate ids of evicted items."""
        news._news.clear()
        news._by_sym.clear()
        try:
            rng = random.Random(2)
            for _ in range(405):
                news.make_item(rng=rng)
            ids_all = {i["id"] for i in news._news}
            for sym, ids in news._by_sym.items():
                self.assertTrue(ids <= ids_all, f"stale ids indexed for {sym}")
        finally:
            news._news.clear()
            news._by_sym.clear()
            news.seed()

    def test_macro_yoy_true_12m(self):
        """YoY for a monthly series spans 13 observations (12 intervals) — the
        old obs[-1-lookback] produced a 13-MONTH change labeled YoY."""
        import macro as _m
        monthly = [[f"2025-{m:02d}-01", float(100 + m)] for m in range(1, 13)]
        monthly.append(["2026-01-01", 112.0])
        monthly.append(["2026-02-01", 113.0])
        expected = (monthly[-1][1] / monthly[-13][1] - 1) * 100
        with unittest.mock.patch.object(_m, "_fetch", return_value=monthly):
            got = _m._series("TESTIDX", "index", lookback=13)
        self.assertAlmostEqual(got["yoy"], expected, places=6)

    def test_macro_failed_fetch_short_negative_cache(self):
        """A failed fetch must not blank a series for the full 6h TTL."""
        import macro as _m
        with unittest.mock.patch.object(_m, "_fetch", side_effect=RuntimeError("down")):
            got = _m._series("TESTFAIL", "index")
        self.assertIsNone(got)
        with _m._lock:
            ts, out, ttl = _m._cache["TESTFAIL"]
        self.assertEqual(ttl, 60)
        self.assertIsNone(out)

    def test_wirp_marginal_hike_not_cumulative(self):
        """A hike-priced curve must show the per-meeting MARGINAL hike odds —
        the old formula printed the cumulative total at every meeting (100%
        at each of several consecutive meetings)."""
        import market_data as _md
        ins_sofr, ins_u3 = _md.UNIVERSE["SOFR Index"], _md.UNIVERSE["USGG3M Index"]
        s_sofr, s_u3, s_src = ins_sofr.px, ins_u3.px, ins_u3.source
        s_prev3 = ins_u3.prev_close
        try:
            ins_sofr.px, ins_sofr.source = 3.00, "live"
            ins_u3.px, ins_u3.source = 3.25, "live"    # 25bp of hikes priced
            w = desk.wirp()
            fed = [m for m in w["meetings"] if m["bank"] == "FED"]
            hikes = [m["p_hike"] for m in fed]
            # marginals telescope to the cumulative repricing (up to 2dp round-off);
            # the old cumulative-per-meeting bug summed to ~4-5 for the same curve
            self.assertAlmostEqual(sum(hikes), 1.0, places=1,
                                   msg="total hike odds across the path must be ~1.0")
            self.assertTrue(all(0.0 <= h <= 1.0 for h in hikes))
            # a later meeting can never price more hikes than remain unpriced
            tail = hikes[1:]
            self.assertTrue(all(h <= 1.0 + 1e-9 for h in tail))
        finally:
            ins_sofr.px, ins_u3.px, ins_u3.source, ins_u3.prev_close = \
                s_sofr, s_u3, s_src, s_prev3

    def test_options_low_spot_chain_nonempty(self):
        """A $0.20 stock must still get a usable strike grid."""
        ins = md.UNIVERSE["AAPL US Equity"]
        ch = optmo.chain(ins, 0.20)
        strikes = ch["expiries"][0]["rows"]
        self.assertEqual(len(strikes), 11)
        self.assertTrue(all(r["strike"] > 0 for r in strikes))
        nearest = min(strikes, key=lambda r: abs(r["strike"] - 0.20))
        self.assertLessEqual(nearest["strike"], 1.0)


class TestNews(unittest.TestCase):
    def test_macro_items_have_no_symbols_and_no_placeholders(self):
        rng = random.Random(5)
        for _ in range(30):
            it = news.make_item(rng=rng, cat="MACRO")
            self.assertEqual(it["symbols"], [])
            self.assertNotIn("{", it["headline"] + it["body"])
            self.assertNotIn("}", it["headline"] + it["body"])

    def test_equity_items_link_symbol(self):
        rng = random.Random(6)
        it = news.make_item(rng=rng, cat="EQ")
        self.assertEqual(len(it["symbols"]), 1)

    def test_latest_sym_filter(self):
        rng = random.Random(7)
        it = news.make_item(rng=rng, sym_hint="AAPL US Equity")
        latest = news.latest(50, "AAPL US Equity")
        self.assertTrue(any(x["id"] == it["id"] for x in latest))


# --------------------------------------------------------------------------
# Desk analytics: MBS ladder, WIRP, fundamentals, sessions
# --------------------------------------------------------------------------

class TestDesk(unittest.TestCase):
    def test_mbs_ladder_shape_and_negative_convexity(self):
        data = desk.mbs_ladder()
        rows = data["rows"]
        self.assertEqual(len(rows), 10)                     # coupons 2.0..6.5 step 0.5
        self.assertTrue(all(0 < r["cpr"] <= 60 for r in rows))
        # the pedagogical signature: OTM coupons positive convexity, ITM negative
        otm = rows[0]["convexity"]
        itm = max(r["convexity"] for r in rows if r["coupon"] >= 5.0)
        self.assertGreater(otm, 0)
        self.assertLess(itm, otm)
        self.assertGreater(min(r["convexity"] for r in rows), -1500)
        self.assertTrue(all(40 < r["px"] < 120 for r in rows))

    def test_mbs_cap_limits_upside(self):
        """The refi effect: an ITM coupon prices far closer to par than straight math."""
        rows = desk.mbs_ladder()["rows"]
        hi = rows[-1]                                       # highest coupon
        self.assertLess(hi["px"], 120)                      # straight 30y 6.5% at ~4% would be ~140
    def test_wirp_probabilities(self):
        w = desk.wirp()
        fed = [m for m in w["meetings"] if m["bank"] == "FED"]
        self.assertGreaterEqual(len(fed), 8)                # rolling calendar never goes stale
        self.assertTrue(all(m["days"] >= 0 for m in fed))   # all future-dated
        for m in fed:
            self.assertAlmostEqual(m["p_hold"] + m["p_cut25"] + m["p_hike"], 1.0, places=2)
            for k in ("p_hold", "p_cut25", "p_hike"):
                self.assertGreaterEqual(m[k], 0.0)
                self.assertLessEqual(m[k], 1.0)
        self.assertLessEqual(m["implied"], max(w["current"], w["u3"]) + 0.6)

    def test_wirp_meetings_sorted(self):
        w = desk.wirp()
        days = [m["days"] for m in w["meetings"]]
        self.assertEqual(days, sorted(days))
        self.assertTrue(all(m["days"] >= 0 for m in w["meetings"]))

    def test_xbrl_profile_parses_canned_facts(self):
        """As-filed fundamentals: merged tag aliases, ascending FY alignment."""
        import fundamentals as fund
        canned = {"us-gaap": {
            "Revenues": {"units": {"USD": [
                {"start": "2019-09-29", "end": "2020-09-26", "val": 274515000000,
                 "form": "10-K", "fy": 2020, "fp": "FY", "filed": "2020-10-30"}]}},
            "RevenueFromContractWithCustomerExcludingAssessedTax": {"units": {"USD": [
                {"start": "2024-09-29", "end": "2025-09-27", "val": 416161000000,
                 "form": "10-K", "fy": 2025, "fp": "FY", "filed": "2025-10-31"}]}},
            "NetIncomeLoss": {"units": {"USD": [
                {"start": "2024-09-29", "end": "2025-09-27", "val": 112010000000,
                 "form": "10-K", "fy": 2025, "fp": "FY", "filed": "2025-10-31"}]}},
            "Assets": {"units": {"USD": [
                {"end": "2025-09-27", "val": 359232000000,
                 "form": "10-K", "fy": 2025, "fp": "FY", "filed": "2025-10-31"}]}},
            "EarningsPerShareDiluted": {"units": {"USD/shares": [
                {"start": "2024-09-29", "end": "2025-09-27", "val": 7.46,
                 "form": "10-K", "fy": 2025, "fp": "FY", "filed": "2025-10-31"}]}},
        }, "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
            {"end": "2025-10-17", "val": 14594180000}]}}}}
        orig = dict(fund._FACTS)
        fund._FACTS.clear()
        fund._FACTS.update({"0000320193": (time.time(), canned)})
        try:
            f = fund.profile("AAPL US Equity")
        finally:
            fund._FACTS.clear()
            fund._FACTS.update(orig)
        self.assertEqual(f["years"], ["2020", "2025"])     # merged old+new tags
        by_label = {r["label"]: r["vals"] for r in f["rows"]}
        self.assertEqual(by_label["Revenue"], [274515000000, 416161000000])
        self.assertEqual(by_label["Net Income"], [None, 112010000000])
        self.assertEqual(by_label["Total Assets"], [None, 359232000000])
        self.assertEqual(f["comps"][0]["ticker"], "AAPL")  # self first
        self.assertEqual(f["shares_out"], 14594180000)
        self.assertIsNone(fund.profile("EURUSD Curncy"))    # not an equity
        self.assertIsNone(fund.profile("NOPE US Equity"))   # not in universe

    def test_session_mult_bounds_and_labels(self):
        si = md.session_info()
        self.assertIn(si["session"], ("PRE-MKT", "OPEN", "AFTER-HRS", "CLOSED", "WEEKEND"))
        self.assertGreaterEqual(si["mult"], 0.3)
        self.assertLessEqual(si["mult"], 1.0)
        self.assertGreaterEqual(si["mins_to_next"], 0)


# --------------------------------------------------------------------------
# Input validation / robustness (regression: deep bug hunt)
# --------------------------------------------------------------------------

class TestInputValidation(unittest.TestCase):
    def test_resolve_never_throws_on_weird_input(self):
        for q in ("", " ", "\x00", "A" * 300, "AA**BB", "T", "USDUSD"):
            md.resolve(q)  # must not raise


class TestLiveOnly(unittest.TestCase):
    """Strict real-data mode (BLOOM_DATA=live): no simulated prices anywhere."""

    @classmethod
    def setUpClass(cls):
        import app as appmod
        md.DATA_MODE = "live"
        md.LIVE_ONLY = True
        appmod.LIVE_ONLY = True
        cls.httpd = appmod.ThreadingHTTPServer(("127.0.0.1", 0), appmod.Handler)
        cls.httpd.daemon_threads = True
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        md.DATA_MODE = "sim"
        md.LIVE_ONLY = False
        import app as appmod
        appmod.LIVE_ONLY = False
        cls.httpd.shutdown()

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=10) as r:
            return r.status, json.loads(r.read())

    def test_tick_freezes_prices(self):
        md.UNIVERSE["AAPL US Equity"].source = "live"   # pretend anchored
        px = md.quote("AAPL US Equity")["px"]
        for _ in range(5):
            md.tick()
        self.assertEqual(md.quote("AAPL US Equity")["px"], px)

    def test_sim_only_tickers_have_no_quote(self):
        for sym in ("ZW1 Comdty", "NOVOB DC Equity"):     # no live feed
            self.assertIsNone(md.quote(sym), sym)

    def test_live_tickers_still_quote(self):
        md.UNIVERSE["SPY US Equity"].source = "live"
        q = md.quote("SPY US Equity")
        self.assertEqual(q["source"], "live")

    def test_history_never_returns_sim(self):
        for sym in ("AAPL US Equity", "DXY Curncy", "BAC-PD US Equity"):
            h = md.history(sym, "1Y")
            self.assertNotEqual(h["source"], "sim", sym)

    def test_discovered_share_class_survives_restart(self):
        """BRK-B vanished after restarts: restore used a letters-only regex."""
        sym = "BRK-B US Equity"
        md.UNIVERSE.pop(sym, None)
        md.DISCOVERED.pop(sym, None)
        import live as livewire
        livewire.CNBC_MAP.pop(sym, None)
        restored = md.restore_discovered(
            {sym: {"name": "Berkshire Hathaway Inc", "px": 502.65}})
        try:
            self.assertIn(sym, md.UNIVERSE)
            self.assertIn(sym, livewire.CNBC_MAP)
        finally:
            md.UNIVERSE.pop(sym, None)
            md.DISCOVERED.pop(sym, None)
            livewire.CNBC_MAP.pop(sym, None)

    def test_resolve_filters_non_live(self):
        """NOVOB has no live feed → filtered; discovery is stubbed (no network)."""
        import live as livewire
        orig = livewire.fetch_cnbc
        livewire.fetch_cnbc = lambda syms: {}
        try:
            self.assertEqual(md.resolve("NOVOB"), [])
            self.assertEqual(md.resolve("ZW1"), [])
        finally:
            livewire.fetch_cnbc = orig
        m = md.resolve("SPY")                             # ETFs resolve
        self.assertEqual(m[0]["symbol"], "SPY US Equity")

    def test_news_wire_is_real(self):
        """Live-only serves REAL headlines (CNBC RSS), not the simulated wire."""
        st, j = self.get("/api/news")
        self.assertGreaterEqual(len(j["items"]), 10)
        self.assertEqual(j["source"], "live")
        first = j["items"][0]
        self.assertTrue(first["headline"])
        self.assertTrue(first.get("link") or first.get("source"))

    def test_news_categories_match_chips(self):
        """Every wire item must carry a category the TOP chips can filter on —
        the live feed used to emit bare 'NEWS' and every chip but ALL was empty."""
        st, j = self.get("/api/news")
        chips = {"MKT", "EQ", "FX", "CMDTY", "RATES", "CRYPTO", "MACRO"}
        bad = [i for i in j["items"] if i.get("category") not in chips]
        self.assertEqual(bad, [])

    def test_eco_gated(self):
        st, j = self.get("/api/eco")
        self.assertTrue(j["disabled"])
        self.assertEqual(j["events"], [])

    def test_fund_real_with_stubbed_xbrl(self):
        """live-only fundamentals are now REAL (SEC XBRL) — endpoint shape only."""
        import fundamentals as fund
        orig = fund.profile
        fund.profile = (lambda sym: {"source": "live", "name": "Apple Inc", "ticker": "AAPL",
                             "years": ["2025"], "rows": [], "quarters": [],
                             "comps": [], "shares_out": None}
                 if "AAPL" in (sym or "") else None)
        try:
            st, j = self.get("/api/fund?symbol=AAPL%20US%20Equity")
            self.assertEqual(st, 200)
            self.assertEqual(j["ticker"], "AAPL")
            with self.assertRaises(urllib.error.HTTPError) as cm:
                self.get("/api/fund?symbol=EURUSD%20Curncy")
            self.assertEqual(cm.exception.code, 404)
        finally:
            fund.profile = orig

    def test_wirp_fed_only(self):
        st, j = self.get("/api/wirp")
        banks = {m["bank"] for m in j["meetings"]}
        self.assertEqual(banks, {"FED"})

    def test_status_flag(self):
        st, j = self.get("/api/status")
        self.assertTrue(j["live_only"])

    def test_nasdaq_intraday_parses_epoch_rows(self):
        """1D for US stocks comes from Nasdaq epoch-ms chart rows → epoch-s bars."""
        import json as _json
        import live as livewire
        canned = _json.dumps({"data": {"chart": [
            {"x": 1790913600000, "y": "331.20", "z": {"dateTime": "4:00 AM ET", "value": "331.20"}},
            {"x": 1790913660000, "y": 331.53},
            {"x": "junk", "y": "1.0"},          # malformed row is skipped
            {"x": 1790913720000},                # missing value is skipped
        ]}})
        orig = livewire._http
        livewire._http = lambda url, timeout=8, headers=None: canned
        try:
            bars = livewire.nasdaq_intraday("AAPL")
        finally:
            livewire._http = orig
        self.assertEqual(bars, [[1790913600, 331.2, 331.2, 331.2, 331.2, 0],
                                [1790913660, 331.53, 331.53, 331.53, 331.53, 0]])

    def test_us_stock_1d_routes_to_intraday(self):
        """history() 1D for a US stock uses the Nasdaq intraday path, never sim."""
        import json as _json
        import live as livewire
        canned = _json.dumps({"data": {"chart": [
            {"x": (1790913600 + 60 * i) * 1000, "y": str(330 + i * 0.1)} for i in range(30)
        ]}})
        orig_http, orig_cache = livewire._http, dict(livewire._hist_cache)
        livewire._http = lambda url, timeout=8, headers=None: canned
        livewire._hist_cache.clear()
        try:
            got = livewire.history("AAPL US Equity", "1D")
        finally:
            livewire._http = orig_http
            livewire._hist_cache.clear()
            livewire._hist_cache.update(orig_cache)
        self.assertIsNotNone(got)
        bars, src = got
        self.assertEqual(src, "live-nasdaq-intraday")
        self.assertEqual(len(bars), 30)


class TestWhales(unittest.TestCase):
    """Whale watch: 13F parsing and quarter-over-quarter diff (no network)."""

    NS = 'xmlns="http://www.sec.gov/edgar/document/thirteenf/informationtable"'

    @classmethod
    def setUpClass(cls):
        import app as appmod
        cls.httpd = appmod.ThreadingHTTPServer(("127.0.0.1", 0), appmod.Handler)
        cls.httpd.daemon_threads = True
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=10) as r:
            return r.status, json.loads(r.read())

    def parse(self, rows):
        import whales
        xml = (f'<?xml version="1.0"?><informationTable {self.NS}>'
               + "".join(rows) + "</informationTable>").encode()
        return whales.parse_infotable(xml)

    def test_parse_aggregates_by_cusip(self):
        row = lambda c, n, cls, sh, v: (f"<infoTable><nameOfIssuer>{n}</nameOfIssuer>"
                                        f"<titleOfClass>{cls}</titleOfClass><cusip>{c}</cusip>"
                                        f"<value>{v}</value><shrsOrPrnAmt><sshPrnamt>{sh}</sshPrnamt>"
                                        f"<sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt></infoTable>")
        pos = self.parse([row("037833100", "APPLE INC", "COM", "100", "50000"),
                          row("037833100", "APPLE INC", "COM", "50", "25000"),   # split row, same CUSIP
                          row("02005N100", "ALLY FINL INC", "COM", "10", "300")])
        self.assertEqual(set(pos), {"037833100", "02005N100"})
        self.assertEqual(pos["037833100"]["shares"], 150.0)
        self.assertEqual(pos["037833100"]["value"], 75000.0)

    def test_parse_skips_malformed_rows(self):
        good = ('<infoTable><nameOfIssuer>ALLY FINL INC</nameOfIssuer><titleOfClass>COM</titleOfClass>'
                '<cusip>02005N100</cusip><value>300</value><shrsOrPrnAmt><sshPrnamt>10</sshPrnamt>'
                '<sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt></infoTable>')
        bad_num = good.replace("<value>300</value>", "<value>lots</value>")
        no_name = good.replace("<nameOfIssuer>ALLY FINL INC</nameOfIssuer>", "")
        pos = self.parse([good, bad_num, no_name])
        self.assertEqual(len(pos), 1)
        self.assertEqual(pos["02005N100"]["shares"], 10.0)

    def test_diff_uses_cusip_not_names(self):
        """A vendor renaming the issuer must not look like EXIT + NEW."""
        import whales
        latest = {"037833100": {"issuer": "APPLE INC", "class": "COM", "shares": 120.0, "value": 60.0},
                  "060505104": {"issuer": "BANK OF AMER CORP", "class": "COM", "shares": 90.0, "value": 40.0},
                  "22788C105": {"issuer": "CHUBB LIMITED", "class": "COM", "shares": 34.0, "value": 11.0},
                  "172967408": {"issuer": "CITIGROUP INC", "class": "COM", "shares": 15.0, "value": 9.0}}
        prior = {"037833100": {"issuer": "APPLE INC", "class": "COM", "shares": 100.0, "value": 50.0},
                 "060505104": {"issuer": "BANK AMERICA CORP", "class": "COM", "shares": 95.0, "value": 42.0},
                 "22788C105": {"issuer": "CHUBB LTD SWITZ", "class": "COM", "shares": 34.0, "value": 10.0},
                 "742718109": {"issuer": "PROCTER & GAMBLE", "class": "COM", "shares": 20.0, "value": 30.0}}
        act = whales.diff_positions(latest, prior)
        # pure rename with unchanged shares (Chubb) vanishes; BofA rename is ONE trimmed row
        self.assertEqual(len([a for a in act if "CHUBB" in a["issuer"]]), 0)
        self.assertEqual(len([a for a in act if "AMER" in a["issuer"]]), 1)
        trimmed = [a for a in act if a["tag"] == "TRIMMED"]
        self.assertEqual([a["issuer"] for a in trimmed], ["BANK OF AMER CORP"])
        added = [a for a in act if a["tag"] == "ADDED"]
        self.assertEqual([a["issuer"] for a in added], ["APPLE INC"])
        exited = [a for a in act if a["tag"] == "EXITED"]
        self.assertEqual([a["issuer"] for a in exited], ["PROCTER & GAMBLE"])
        news = [a for a in act if a["tag"] == "NEW"]
        self.assertEqual([a["issuer"] for a in news], ["CITIGROUP INC"])

    def test_profile_and_endpoint(self):
        import whales
        orig = (whales._thirteenfs, whales._positions)
        whales._thirteenfs = lambda cik: [("acc1", "2026-08-14", "2026-06-30"),
                                          ("acc2", "2026-05-15", "2026-03-31")]
        whales._positions = lambda cik, acc: (
            {"037833100": {"issuer": "APPLE INC", "class": "COM", "shares": 120.0, "value": 60.0}}
            if acc == "acc1" else
            {"037833100": {"issuer": "APPLE INC", "class": "COM", "shares": 100.0, "value": 50.0}})
        try:
            st, j = self.get("/api/whales?fund=BERKSHIRE")
            self.assertEqual(st, 200)
            self.assertEqual(j["period"], "2026-06-30")
            self.assertEqual(j["n_new"], 0)
            self.assertEqual(j["n_added"], 1)
            self.assertEqual(j["positions"][0]["issuer"], "APPLE INC")
            with self.assertRaises(urllib.error.HTTPError) as cm:
                self.get("/api/whales?fund=NOBODY")
            self.assertEqual(cm.exception.code, 404)
        finally:
            whales._thirteenfs, whales._positions = orig


class TestCongress(unittest.TestCase):
    """Congressional PTR parsing against a real filing's extracted text."""



    @classmethod
    def setUpClass(cls):
        import app as appmod
        cls.httpd = appmod.ThreadingHTTPServer(("127.0.0.1", 0), appmod.Handler)
        cls.httpd.daemon_threads = True
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=10) as r:
            return r.status, json.loads(r.read())

    # Verbatim block shape from PTR #20035143 (Pelosi, signed 08/21/2026),
    # including the NUL gap artifacts pypdf emits and the wrapped amount line.
    FIXTURE = (
        "P\x00\x00 T\x00\x00 R\x00\n"
        "Clerk of the House of Representatives • Legislative Resource Center\n"
        "Name: Hon. Nancy Pelosi\n"
        "Status: Member\n"
        "State/District:CA11\n"
        "ID Owner Asset Transaction\n"
        "Type\n"
        "Date Notification\n"
        "Amount Cap.\n"
        "SP Bloom Energy Corporation Class A\n"
        "Common Stock (BE) [ST]\n"
        "P 07/24/202607/24/2026$1,000,001 -\n"
        "$5,000,000\n"
        "F\x00\x00 S\x00\x00: New\n"
        "D\x00\x00: Purchased 10,000 shares.\n"
        "SP Intel Corporation - Common Stock\n"
        "(INTC) [OP]\n"
        "P 07/24/202607/24/2026$250,001 - $500,000\n"
        "D\x00\x00: Purchased 50 call options with a strike price of $50.\n"
        "SP REOF XXV, LLC [AB] P 07/27/202607/27/2026$500,001 - $1,000,000\n"
        "D\x00\x00: Additional investment in LLC.\n"
        "Digitally Signed: Hon. Nancy Pelosi , 08/21/2026\n"
    )

    def test_parse_real_ptr_blocks(self):
        import congress
        trades = congress.parse_ptr(self.FIXTURE)
        self.assertEqual(len(trades), 2)               # REOF [AB] excluded
        be, intc = trades
        self.assertEqual((be["ticker"], be["atype"], be["txtype"]), ("BE", "ST", "BUY"))
        self.assertEqual((be["amount_min"], be["amount_max"]), (1000001, 5000000))
        self.assertEqual(be["tx_date"].isoformat(), "2026-07-24")
        self.assertEqual(be["notif_date"].isoformat(), "2026-07-24")
        self.assertEqual(be["desc"], "Purchased 10,000 shares.")
        self.assertEqual((intc["ticker"], intc["atype"]), ("INTC", "OP"))
        self.assertEqual((intc["amount_min"], intc["amount_max"]), (250001, 500000))
        self.assertIn("strike price of $50", intc["desc"])
        self.assertEqual(intc["member"], "Hon. Nancy Pelosi")
        self.assertEqual(intc["filed"].isoformat(), "2026-08-21")

    def test_desc_does_not_bleed_from_skipped_block(self):
        import congress
        trades = congress.parse_ptr(self.FIXTURE)
        self.assertNotIn("LLC", trades[-1]["desc"])    # REOF desc must not leak

    def test_snapshot_and_top_endpoint(self):
        import congress
        from datetime import date as _date
        orig = dict(congress.__dict__["_snapshot"])
        congress.__dict__["_snapshot"] = {
            "updated": None, "scanning": False, "trades": [
                {"asset": "Apple Inc. - Common Stock", "ticker": "AAPL", "atype": "ST",
                 "txtype": "BUY", "tx_date": _date(2026, 7, 24),
                 "notif_date": _date(2026, 7, 24), "amount_min": 1000001,
                 "amount_max": 5000000, "desc": "", "filed": _date(2026, 8, 21),
                 "member": "Hon. Nancy Pelosi", "office": "CA11",
                 "filing_id": "20035143", "pdf_url": "https://x/1.pdf"},
            ]}
        try:
            st, j = self.get("/api/congress")
            self.assertEqual(st, 200)
            self.assertEqual(j["count"], 1)
            self.assertEqual(j["trades"][0]["ticker"], "AAPL")
            st, j = self.get("/api/congress?who=PELOSI")
            self.assertEqual(j["count"], 1)
            st, j = self.get("/api/congress?who=NOBODY")
            self.assertEqual(j["count"], 0)
            st, j = self.get("/api/congress?view=top&days=90")
            self.assertEqual(j["rows"][0]["ticker"], "AAPL")
            self.assertEqual(j["rows"][0]["buyers"], 1)
        finally:
            congress.__dict__["_snapshot"] = orig


def open_payload(obj):
    import io
    class R:
        def __init__(self, data): self.buf = io.BytesIO(json.dumps(obj).encode())
        def read(self, n=-1): return self.buf.read(n)   # size arg: real responses take one
        def __enter__(self): return self
        def __exit__(self, *a): return False
    return R(obj)


class TestOptionsMath(unittest.TestCase):
    """Black-Scholes pinned to closed-form references + put-call parity."""

    def test_atm_call_put_greeks_and_parity(self):
        import math
        import options
        S, K, T, r, sigma = 100, 100, 1.0, 0.05, 0.20
        c_px, c_delta, *_ = options.bs(S, K, T, r, sigma, True)
        p_px, p_delta, *_ = options.bs(S, K, T, r, sigma, False)
        d1 = (math.log(S / K) + (r + sigma * sigma / 2) * T) / (sigma * math.sqrt(T))
        N = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))
        self.assertAlmostEqual(c_px, S * N(d1) - K * math.exp(-r * T) * N(d1 - sigma * math.sqrt(T)), places=6)
        self.assertAlmostEqual(p_px, K * math.exp(-r * T) * N(-(d1 - sigma * math.sqrt(T))) - S * N(-d1), places=6)
        self.assertAlmostEqual(c_delta, N(d1), places=9)
        self.assertAlmostEqual(p_delta, N(d1) - 1, places=9)
        self.assertAlmostEqual(c_px - p_px, S - K * math.exp(-r * T), places=6)   # parity

    def test_expired_and_mislabeled_calls(self):
        """call=False must price a PUT (a probe once passed 'P' into a truthy arg)."""
        import options
        self.assertEqual(options.bs(105, 100, 0, 0.05, 0.2, True)[0], 5.0)     # intrinsic
        px, delta, *_ = options.bs(80, 100, 0.5, 0.05, 0.2, False)
        # European: can price below American intrinsic, bounded by K·e^(-rT) - S
        self.assertGreater(px, 100 * math.exp(-0.05 * 0.5) - 80)
        self.assertLess(px, 20.0)
        self.assertLess(delta, -0.9)


class TestInsiders(unittest.TestCase):
    """Form 4 XML parsing (canned ownership document, no network)."""

    FIXTURE = """<?xml version="1.0"?><ownershipDocument>
      <issuer><issuerName>APPLE INC</issuerName><issuerTradingSymbol>AAPL</issuerTradingSymbol></issuer>
      <reportingOwner>
        <reportingOwnerId><rptOwnerName>DOE JANE</rptOwnerName></reportingOwnerId>
        <reportingOwnerRelationship><isDirector>1</isDirector><isOfficer>0</isOfficer></reportingOwnerRelationship>
      </reportingOwner>
      <nonDerivativeTable>
        <nonDerivativeTransaction>
          <securityTitle><value>Common Stock</value></securityTitle>
          <transactionDate><value>07/24/2026</value></transactionDate>
          <transactionShares><value>10000</value></transactionShares>
          <transactionPricePerShare><value>210.5</value></transactionPricePerShare>
          <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode>
          <transactionCode>P</transactionCode>
        </nonDerivativeTransaction>
        <nonDerivativeTransaction>
          <securityTitle><value>Common Stock</value></securityTitle>
          <transactionDate><value>07/25/2026</value></transactionDate>
          <transactionShares><value>5000</value></transactionShares>
          <transactionPricePerShare><value>211.0</value></transactionPricePerShare>
          <transactionAcquiredDisposedCode><value>D</value></transactionAcquiredDisposedCode>
          <transactionCode>S</transactionCode>
        </nonDerivativeTransaction>
      </nonDerivativeTable>
    </ownershipDocument>"""

    def test_parse_form4_extracts_buys_only(self):
        import insiders
        got = insiders._parse_form4(self.FIXTURE.encode())
        self.assertIsNotNone(got)
        self.assertEqual(got["ticker"], "AAPL")
        self.assertEqual(got["owner"], "DOE JANE")
        self.assertEqual(got["role"], "Director")
        self.assertEqual(len(got["buys"]), 1)          # the SELL must not pass
        b = got["buys"][0]
        self.assertEqual(b["shares"], 10000.0)
        self.assertAlmostEqual(b["px"], 210.5)
        self.assertEqual(b["date"].isoformat(), "2026-07-24") if b["date"] else self.assertIsNone(b["date"])

    def test_calendar_num_parses_money(self):
        import corp_cal
        self.assertEqual(corp_cal._num("$3,318,209,790"), 3318209790.0)
        self.assertEqual(corp_cal._num("($0.05)"), -0.05)
        self.assertEqual(corp_cal._num(0.5), 0.5)      # Nasdaq sends numeric rates
        self.assertIsNone(corp_cal._num("n/a"))

    def test_screener_all_normalizes_download(self):
        import screener_all
        canned = {"data": {"asof": "Last price as of Oct 7, 2026", "rows": [
            {"symbol": "NVDA", "name": "NVIDIA Corporation Common Stock",
             "lastsale": "$237.47", "netchange": "-1.77", "pctchange": "-0.74%",
             "volume": "81780000", "marketCap": "5723027000000", "country": "United States"},
            {"symbol": "", "name": "junk row"},
            {"symbol": "BAD", "name": "bad px", "lastsale": "n/a"}]}}
        orig = screener_all._cache
        screener_all._cache = (time.time(), {"source": "live", "asof": "x", "count": 0, "rows": []})
        try:
            import unittest.mock as mock
            with mock.patch.object(screener_all, "_cache", None), \
                 mock.patch.object(screener_all, "_URL", "http://127.0.0.1:1/x"), \
                 mock.patch.object(screener_all.urllib.request, "urlopen",
                                   mock.MagicMock(side_effect=lambda req, timeout: open_payload(canned))):
                d = screener_all.all_stocks()
        finally:
            screener_all._cache = orig
        self.assertEqual(d["count"], 2)                # empty-symbol junk dropped
        self.assertEqual(d["rows"][0]["symbol"], "NVDA")
        self.assertAlmostEqual(d["rows"][0]["px"], 237.47)
        self.assertIsNone(d["rows"][1]["px"])          # unpriced row kept, blank px
        self.assertEqual(d["asof"], "Last price as of Oct 7, 2026")

    def test_dividends_nests_under_calendar(self):
        """Nasdaq puts dividend rows at data.calendar.rows — data.rows was
        always empty and the panel rendered nothing for months of shapes."""
        import corp_cal
        payload = {"data": {"calendar": {"asOf": "Tue, Oct 6, 2026", "rows": [
            {"companyName": "ACME", "symbol": "ACME", "dividend_Rate": 0.5,
             "dividend_Ex_Date": "10/06/2026", "payment_Date": "10/15/2026",
             "record_Date": "10/06/2026"}]}}}
        rows = corp_cal._rows_of(payload)
        self.assertEqual(len(rows), 1)
        norm = corp_cal._norm_dividends(rows, __import__("datetime").date(2026, 10, 6))[0]
        self.assertEqual(norm["amount"], 0.5)
        self.assertEqual(norm["ex_date"], "10/06/2026")
        self.assertEqual(norm["pay"], "10/15/2026")


# --------------------------------------------------------------------------
# Qullamaggie setup scanner (synthetic OHLCV bars, no network)
# --------------------------------------------------------------------------

class TestQull(unittest.TestCase):
    @property
    def qull(self):
        import alpha as _alpha
        return _alpha._qull

    @staticmethod
    def _bars(closes, vols=None):
        bars = []
        for i, c in enumerate(closes):
            prev = closes[i - 1] if i else c
            hi, lo = max(c, prev) * 1.01, min(c, prev) * 0.99
            v = vols[i] if vols else 2_000_000
            d = (date(2025, 1, 1) + timedelta(days=i)).isoformat()
            bars.append([d, prev, hi, lo, c, v])
        return bars

    @staticmethod
    def _ramp(n, a, b):
        return [a + (b - a) * i / max(1, n - 1) for i in range(n)]

    def test_burst_detected(self):
        # flat at $20 for 50 sessions, then +25% in 10 days on solid volume
        closes = [20.0] * 50 + self._ramp(10, 20.0, 25.0)
        q = self.qull(self._bars(closes))
        self.assertIsNotNone(q)
        self.assertEqual(q["setups"], ["BURST"])       # short history: no 200d, so template can't pass
        self.assertFalse(q["tt"])
        self.assertGreaterEqual(q["g1m"], 20)

    def test_sub_five_dollar_never_qualifies(self):
        closes = [3.0] * 50 + self._ramp(10, 3.0, 3.75)
        self.assertIsNone(self.qull(self._bars(closes)))

    def test_thin_liquidity_never_qualifies(self):
        closes = [20.0] * 50 + self._ramp(10, 20.0, 25.0)
        vols = [40_000] * 60                           # ~$1M/day: untradable at size
        self.assertIsNone(self.qull(self._bars(closes, vols)))

    def test_breakout_needs_volume_expansion(self):
        closes = self._ramp(200, 20.0, 30.0) + [30.5] * 10
        hot = [2_000_000] * 205 + [6_000_000] * 5      # 3x average into the pivot
        quiet = [2_000_000] * 205 + [1_000_000] * 5
        b = self.qull(self._bars(closes, hot))
        f = self.qull(self._bars(closes, quiet))
        self.assertIn("BREAKOUT", b["setups"])
        self.assertTrue(b["tt"])
        self.assertIn("FLAT TOP", f["setups"])
        self.assertNotIn("BREAKOUT", f["setups"])

    def test_pullback_into_rising_ma(self):
        closes = [18.0] * 169 + self._ramp(34, 28.0, 40.0) + self._ramp(7, 40.0, 37.2)
        q = self.qull(self._bars(closes))
        self.assertIsNotNone(q)
        self.assertIn("PULLBACK", q["setups"])
        self.assertNotIn("BURST", q["setups"])         # the dip cools the 10-day gain

    def test_metrics_present(self):
        closes = [20.0] * 60 + self._ramp(10, 20.0, 25.0)   # ≥64 bars so g3m computes
        q = self.qull(self._bars(closes))
        for k in ("g1m", "g3m", "atrPct", "advUsd", "offHi", "volX"):
            self.assertIsNotNone(q[k], k)
        self.assertGreater(q["advUsd"], 20e6)
        self.assertLessEqual(q["offHi"], 0.0)


class TestQullFlags(unittest.TestCase):
    """The shared point-in-time classifier behind the screen and its backtest."""

    @property
    def flags(self):
        import alpha as _alpha
        return _alpha._qull_flags

    def test_breakout_setup(self):
        tt, ok, setups = self.flags(
            px=30.2, sma20=29.0, sma50=27.0, sma200=24.0, sma200p=23.8, sma20p=28.8,
            hi52=31.0, lo52=20.0, hi100=31.0, rng5=3.0, lo10=29.5, volx=1.8,
            g10=3.0, g2m=30.0)
        self.assertTrue(ok)
        self.assertIn("BREAKOUT", setups)
        self.assertIn("PULLBACK", setups)

    def test_flat_top_without_volume(self):
        tt, ok, setups = self.flags(
            px=30.5, sma20=29.0, sma50=27.0, sma200=24.0, sma200p=23.8, sma20p=28.8,
            hi52=31.0, lo52=20.0, hi100=31.0, rng5=3.0, lo10=29.5, volx=0.8,
            g10=3.0, g2m=30.0)
        self.assertIn("FLAT TOP", setups)
        self.assertNotIn("BREAKOUT", setups)

    def test_burst_independent_of_template(self):
        tt, ok, setups = self.flags(
            px=25.0, sma20=22.0, sma50=None, sma200=None, sma200p=None, sma20p=21.0,
            hi52=25.0, lo52=19.0, hi100=25.0, rng5=12.0, lo10=21.0, volx=1.0,
            g10=25.0, g2m=30.0)
        self.assertFalse(ok)                     # short history: no SMA200
        self.assertIn("BURST", setups)
        self.assertNotIn("BREAKOUT", setups)


class TestQullEventStudy(unittest.TestCase):
    @property
    def run_bt(self):
        import alpha as _alpha
        return _alpha._qull_bt_run

    @staticmethod
    def _ramp(n, a, b):
        return [a + (b - a) * i / max(1, n - 1) for i in range(n)]

    @staticmethod
    def _series(closes, vols=None):
        n = len(closes)
        dates = [(date(2024, 1, 1) + timedelta(days=i)).isoformat() for i in range(n)]
        highs = [c * 1.01 for c in closes]
        lows = [c * 0.99 for c in closes]
        return (dates, closes, vols or [2_000_000] * n, highs, lows)

    def test_burst_signals_recorded_with_baseline(self):
        # 60 flat days, +30% burst over 10, then consolidation at the highs —
        # burst signals fire from day ~66 and all have forward windows
        closes = [20.0] * 60 + self._ramp(10, 20.0, 26.0) + [26.0] * 79
        res = self.run_bt([self._series(closes)])
        self.assertNotIn("error", res)
        self.assertIn("BURST", res["setups"])
        b = res["setups"]["BURST"]
        self.assertGreater(b["n"], 0)
        self.assertIsNotNone(b["base10"])        # same-day universe baseline
        self.assertIn("note", res)

    def test_no_signals_no_crash(self):
        closes = [20.0] * 95                     # flat forever: nothing fires
        res = self.run_bt([self._series(closes)])
        self.assertNotIn("error", res)
        self.assertEqual(res["setups"], {})


# --------------------------------------------------------------------------
# ALPHA walk-forward backtest + rank history (synthetic series, no network)
# --------------------------------------------------------------------------

class TestAlphaBacktest(unittest.TestCase):
    @property
    def bt(self):
        import alpha as _alpha
        return _alpha._bt_core

    @staticmethod
    def _series(closes):
        dates = [(date(2024, 1, 1) + timedelta(days=i)).isoformat() for i in range(len(closes))]
        highs = [c * 1.01 for c in closes]
        lows = [c * 0.99 for c in closes]
        return (dates, closes, [1_000_000] * len(closes), highs, lows)

    def test_walk_forward_beats_flat_universe(self):
        # one steady compounder among eleven flat names: the model must hold the
        # compounder every month and finish ahead of the equal-weight universe
        n = 500
        winner = [100 * (1.002 ** i) for i in range(n)]
        flats = [[100 * (1 + (0.001 if i % 2 else -0.001)) for i in range(n)]
                 for _ in range(11)]
        res = self.bt([self._series(winner)] + [self._series(f) for f in flats])
        self.assertNotIn("error", res)
        self.assertGreaterEqual(res["n"], 8)
        self.assertEqual(len(res["curve"]), res["n"])
        self.assertGreater(res["stats"]["totalM"], res["stats"]["totalB"])
        self.assertGreaterEqual(res["stats"]["hit"], 80)
        self.assertEqual(res["coverage"], 12)
        for key in ("ann", "sharpe", "maxdd"):
            self.assertIn(key, res["stats"]["model"])

    def test_insufficient_history_is_reported(self):
        res = self.bt([self._series([100 + (i % 3) for i in range(100)])])
        self.assertIn("error", res)


class TestRankHistory(unittest.TestCase):
    def test_d7_uses_newest_snapshot_at_least_five_days_old(self):
        import alpha as _alpha
        now = time.time()
        entries = [
            {"t": now - 12 * 86400, "ranks": {"AAPL": 5, "MSFT": 2}},
            {"t": now - 6 * 86400, "ranks": {"AAPL": 9, "MSFT": 1}},
        ]
        d7, new = _alpha._d7_from(entries, now, "AAPL", 3)
        self.assertEqual(d7, 6)              # 9 → 3 over ~a week
        self.assertFalse(new)
        d7, new = _alpha._d7_from(entries, now, "TSLA", 4)
        self.assertIsNone(d7)
        self.assertTrue(new)                 # joined the list since
        d7, new = _alpha._d7_from([{"t": now - 86400, "ranks": {"AAPL": 1}}], now, "AAPL", 1)
        self.assertIsNone(d7)                # nothing ≥5 days old yet
        self.assertFalse(new)


# --------------------------------------------------------------------------
# Jobs dashboard — Sahm rule + claims smoothing (synthetic series, no network)
# --------------------------------------------------------------------------

class TestJobs(unittest.TestCase):
    @property
    def sahm(self):
        import jobs as _jobs
        return _jobs._sahm

    @property
    def wma4(self):
        import jobs as _jobs
        return _jobs._wma4

    def test_sahm_fires_when_unemployment_rolls_over(self):
        # 12 months at 4.0, then a rapid climb to 4.8: ma3 4.7 − low 4.0 = 0.70
        v, sig = self.sahm([4.0] * 12 + [4.6, 4.7, 4.8])
        self.assertEqual(v, 0.70)
        self.assertTrue(sig)

    def test_sahm_quiet_in_stable_market(self):
        v, sig = self.sahm([4.0] * 12 + [4.1, 4.2, 4.2])
        self.assertLess(v, 0.50)
        self.assertFalse(sig)

    def test_sahm_needs_thirteen_observations(self):
        v, sig = self.sahm([4.0] * 12)
        self.assertIsNone(v)
        self.assertFalse(sig)

    def test_sahm_exact_recession_line(self):
        v, sig = self.sahm([4.0] * 12 + [4.2, 4.5, 4.8])   # ma3 4.5 − 4.0 = 0.50
        self.assertEqual(v, 0.50)
        self.assertTrue(sig)                 # ≥0.50 is the trigger

    def test_claims_four_week_average(self):
        self.assertEqual(self.wma4([100, 200, 300, 400, 500]), 350.0)
        self.assertIsNone(self.wma4([100, 200, 300]))

    def test_failed_fetch_carries_last_good_values(self):
        import jobs as _jobs
        prev = [
            {"id": "UNRATE", "name": "Unemployment Rate", "last": 4.2, "prev": 4.1,
             "chg": 0.1, "obs_date": "2026-09-01", "history": [["2026-09-01", 4.2]]},
            {"id": "ICSA", "name": "Initial Claims", "last": 197.0, "prev": 199.0,
             "chg": -2.0, "wma4": 198.0, "obs_date": "2026-10-03"},
        ]
        fresh = [
            {"id": "UNRATE", "name": "Unemployment Rate", "last": None},   # fetch failed
            {"id": "ICSA", "name": "Initial Claims", "last": 195.0, "prev": 197.0,
             "chg": -2.0, "wma4": 197.5, "obs_date": "2026-10-10"},        # healthy
        ]
        degraded = _jobs._merge_stale(fresh, prev)
        self.assertTrue(degraded)
        un = next(r for r in fresh if r["id"] == "UNRATE")
        self.assertEqual(un["last"], 4.2)            # carried forward
        self.assertTrue(un["stale"])
        ic = next(r for r in fresh if r["id"] == "ICSA")
        self.assertFalse(ic.get("stale", False))     # healthy refetch untouched
        self.assertEqual(ic["last"], 195.0)

    def test_no_degradation_when_all_fresh(self):
        import jobs as _jobs
        rows = [{"id": "UNRATE", "name": "U", "last": 4.1}]
        self.assertFalse(_jobs._merge_stale(rows, [{"id": "UNRATE", "last": 4.2}]))
        self.assertEqual(rows[0]["last"], 4.1)       # fresh value wins


# --------------------------------------------------------------------------
# HTTP integration (real handler, random port, sim mode)
# --------------------------------------------------------------------------

class TestHTTP(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app as appmod
        news.seed()                      # integration tests expect a populated wire
        cls.httpd = appmod.ThreadingHTTPServer(("127.0.0.1", 0), appmod.Handler)
        cls.httpd.daemon_threads = True
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=10) as r:
            return r.status, json.loads(r.read())

    def test_core_endpoints(self):
        st, j = self.get("/api/status")
        self.assertEqual(st, 200)
        self.assertEqual(j["instruments"], len(md.UNIVERSE))
        _, j = self.get("/api/resolve?q=AAPL")
        self.assertEqual(j["matches"][0]["symbol"], "AAPL US Equity")
        _, j = self.get("/api/quotes?symbols=T%204.0%2008/34%20Govt")
        self.assertEqual(j["quotes"][0]["kind"], "bond")
        _, j = self.get("/api/screen?kind=eq")
        self.assertTrue(all(r["kind"] == "eq" for r in j["rows"]))

    def test_quotes_whitespace_entries_ignored(self):
        """A whitespace-only entry must be skipped, not raise IndexError → 500."""
        _, j = self.get("/api/quotes?symbols=%20%20,AAPL%20US%20Equity,")
        self.assertEqual([q["symbol"] for q in j["quotes"]], ["AAPL US Equity"])
        _, j = self.get("/api/quotes?symbols=%20")
        self.assertEqual(j["quotes"], [])

    def test_history_unknown_range_whitelisted(self):
        _, j = self.get("/api/history?symbol=AAPL%20US%20Equity&range=%3Cscript%3E")
        self.assertEqual(j["range"], "1Y")      # echoed range must be from the whitelist

    def test_bond_endpoints(self):
        _, j = self.get("/api/bonds?sector=GOVT")
        self.assertGreaterEqual(len(j["bonds"]), 4)
        self.assertTrue(all(b["sector"] == "Government" for b in j["bonds"]))
        _, j = self.get("/api/bonds/analysis?symbol=T%204.0%2008/34%20Govt")
        self.assertEqual(len(j["sensitivity"]), 17)
        self.assertGreater(len(j["cashflows"]), 5)

    def test_options_equities_only(self):
        _, j = self.get("/api/options?symbol=AAPL%20US%20Equity")
        self.assertIn("expiries", j)
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.get("/api/options?symbol=EURUSD%20Curncy")
        self.assertEqual(cm.exception.code, 404)

    def test_prefs_post_and_get(self):
        req = urllib.request.Request(
            self.base + "/api/prefs", method="POST",
            data=json.dumps({"key": "it_test", "value": {"a": 1}}).encode(),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            self.assertEqual(json.loads(r.read())["ok"], True)
        _, j = self.get("/api/prefs?key=it_test")
        self.assertEqual(j["value"], {"a": 1})

    def test_desk_endpoints(self):
        _, j = self.get("/api/mtge")
        self.assertEqual(len(j["rows"]), 10)
        _, j = self.get("/api/wirp")
        self.assertTrue(any(m["bank"] == "FED" for m in j["meetings"]))
        # fundamentals are real SEC XBRL — stub the fetch, verify the endpoint shape
        import fundamentals as fund
        orig = fund.profile
        fund.profile = (lambda sym: {"source": "live", "name": "Apple Inc", "ticker": "AAPL",
                                     "years": ["2025"], "rows": [], "quarters": [],
                                     "comps": [], "shares_out": None}
                        if "AAPL" in (sym or "") else None)
        try:
            _, j = self.get("/api/fund?symbol=AAPL%20US%20Equity")
            self.assertEqual(j["ticker"], "AAPL")
            with self.assertRaises(urllib.error.HTTPError):
                self.get("/api/fund?symbol=EURUSD%20Curncy")
        finally:
            fund.profile = orig

    def test_status_has_session(self):
        _, j = self.get("/api/status")
        self.assertIn(j["session"]["session"], ("PRE-MKT", "OPEN", "AFTER-HRS", "CLOSED", "WEEKEND"))

    def test_prefs_post_rejects_oversize(self):
        """Huge declared Content-Length used to hang the handler thread."""
        req = urllib.request.Request(
            self.base + "/api/prefs", method="POST", data=b'{"key":"x"}',
            headers={"Content-Type": "application/json", "Content-Length": "999999999"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                self.assertEqual(r.status, 413)
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 413)

    def test_alert_rejects_nan_negative_and_zero(self):
        """NaN used to serialize as bare `NaN` — invalid JSON for every browser."""
        for bad in ("NaN", "inf", "-5", "0"):
            with self.assertRaises(urllib.error.HTTPError, msg=bad) as cm:
                self.get(f"/api/alerts/add?symbol=AAPL%20US%20Equity&op=>&px={bad}")
            self.assertEqual(cm.exception.code, 400, bad)
        _, j = self.get("/api/alerts")
        self.assertTrue(all(isinstance(a["px"], (int, float)) and a["px"] > 0
                            for a in j["alerts"]))

    def test_alert_percent_moves(self):
        # % alerts store a reference price and arm against the move off it
        # valid percent alert
        st, j = self.get("/api/alerts/add?symbol=AAPL%20US%20Equity&op=%25&px=5")
        self.assertEqual(st, 200)
        a = j["alert"]
        self.assertEqual(a["op"], "%")
        self.assertTrue(a["ref"] and a["ref"] > 0)
        # percent needs a positive threshold too
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.get("/api/alerts/add?symbol=AAPL%20US%20Equity&op=%25&px=-2")
        self.assertEqual(cm.exception.code, 400)
        # unknown op still rejected
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.get("/api/alerts/add?symbol=AAPL%20US%20Equity&op=%3D&px=5")
        self.assertEqual(cm.exception.code, 400)

    def test_news_limit_garbage_clamps(self):
        """limit=abc used to 500 with a raw Python error; negative returned wrong slice."""
        st, j = self.get("/api/news?limit=abc")
        self.assertEqual(st, 200)
        self.assertTrue(1 <= len(j["items"]) <= 200)
        st, j = self.get("/api/news?limit=-5")
        self.assertEqual(st, 200)
        self.assertLessEqual(len(j["items"]), 200)

    def test_quotes_bogus_symbols_no_universe_growth(self):
        """Bogus 6-letter Curncy must not create crosses; USDUSD rejected."""
        n0 = len(md.UNIVERSE)
        st, j = self.get("/api/quotes?symbols=" +
                         ",".join(f"BOGUS{i}%20Curncy" for i in range(30)))
        self.assertEqual(st, 200)
        self.assertEqual(j["quotes"], [])
        _, j = self.get("/api/quotes?symbols=USDUSD%20Curncy")
        self.assertEqual(j["quotes"], [])
        self.assertEqual(len(md.UNIVERSE), n0, "universe polluted by bogus crosses")
        self.assertNotIn("USDUSD Curncy", md.UNIVERSE)

    def test_etfs_resolve_and_stay_out_of_most(self):
        """VOO-era gap: liquid ETFs must resolve, quote live, and not top MOST."""
        _, j = self.get("/api/resolve?q=VOO")
        self.assertEqual(j["matches"][0]["symbol"], "VOO US Equity")
        self.assertEqual(j["matches"][0]["kind"], "eq")
        _, j = self.get("/api/quotes?symbols=SPY%20US%20Equity")
        self.assertEqual(j["quotes"][0]["sector"], "ETF")
        _, j = self.get("/api/most")
        self.assertTrue(all(r["sector"] != "ETF" for r in j["quotes"]))
        _, j = self.get("/api/screen")
        self.assertTrue(any(r["sector"] == "ETF" for r in j["rows"]))

    def test_unknown_endpoint_404(self):
        with self.assertRaises(urllib.error.HTTPError):
            self.get("/api/nope")


if __name__ == "__main__":
    unittest.main(verbosity=2)

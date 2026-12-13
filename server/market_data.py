#!/usr/bin/env python3
"""
Market data engine for the Bloomberg Terminal clone.

Two data layers:
  1. SIM  — deterministic simulated market. Every instrument has a seeded
     random-walk history (daily + intraday) and ticks once per second.
  2. LIVE — opportunistic anchoring to Yahoo Finance's public chart API.
     When reachable, real prices/history overwrite the simulated anchor for
     watched symbols. Every failure (429, timeout, parse) degrades silently
     back to SIM so the terminal always works offline.

Standard library only.
"""

import math
import random
import re
import threading
import time
import urllib.parse
import urllib.request
import zlib
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")

DATA_MODE = "auto"          # auto | live | sim (set by app.py from env)
LIVE_ONLY = False           # True when DATA_MODE == 'live': no simulated prices, ever
USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
              "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36")

# ---------------------------------------------------------------------------
# Session / time helpers
# ---------------------------------------------------------------------------

def _session_fraction():
    """Fraction of the NY trading day elapsed (0..1), for volume build-up."""
    now = datetime.now(ET)
    if now.weekday() >= 5:
        return 1.0
    mins = (now.hour * 60 + now.minute) - (9 * 60 + 30)
    return max(0.02, min(1.0, mins / 390))


def last_session_open():
    """Epoch seconds of the most recent NY 09:30 open (skips weekends)."""
    now = datetime.now(ET)
    d = now
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    open_dt = d.replace(hour=9, minute=30, second=0, microsecond=0)
    if now < open_dt:
        d -= timedelta(days=1)
        while d.weekday() >= 5:
            d -= timedelta(days=1)
        open_dt = d.replace(hour=9, minute=30, second=0, microsecond=0)
    return open_dt.timestamp()          # true epoch — the client plots Date(t*1000)


def weekday_dates(n):
    """List of n most recent NY weekday session dates, oldest first."""
    out, d = [], datetime.now(ET)
    if d.weekday() >= 5:
        d -= timedelta(days=d.weekday() - 4)
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.strftime("%Y-%m-%d"))
        d -= timedelta(days=1)
    return list(reversed(out))


# ---------------------------------------------------------------------------
# Universe
# ---------------------------------------------------------------------------
# Bloomberg-style symbols: "AAPL US Equity", "SPX Index", "EURUSD Curncy" ...

UNIVERSE = {}          # symbol -> Instrument
_BY_CODE = {}          # 3-letter fx code -> symbol (for synthetic crosses)

CCY_BY_SUFFIX = {"US": "USD", "FP": "EUR", "GY": "EUR", "LN": "GBp", "SW": "CHF",
                 "DC": "DKK", "NA": "EUR", "HK": "HKD", "JT": "JPY", "KS": "KRW",
                 "AU": "AUD", "IN": "INR", "CT": "CAD", "BZ": "BRL"}
YF_SUFFIX = {"FP": ".PA", "GY": ".DE", "LN": ".L", "SW": ".SZ", "DC": ".CO",
             "NA": ".AS", "AU": ".AX", "IN": ".NS", "CT": ".TO", "BZ": ".SA",
             "KS": ".KS", "JT": ".T"}


class Instrument:
    __slots__ = ("symbol", "name", "kind", "sector", "exch", "ccy", "base", "vol",
                 "avg_vol", "dec", "yf", "shares", "eps", "blurb", "region", "unit",
                 "px", "open", "high", "low", "prev_close", "volume", "vwap", "ts",
                 "source", "_mu", "_drets", "_imul", "_live_hist", "lpe", "lcap", "ldiv",
                 "ext")

    def __init__(self, symbol, name, kind, sector, exch, ccy, base, vol, dec,
                 yf=None, avg_vol=0, shares=0, eps=0, blurb="", region="", unit=""):
        self.symbol, self.name, self.kind = symbol, name, kind
        self.sector, self.exch, self.ccy = sector, exch, ccy
        self.base, self.vol, self.dec = float(base), vol, dec
        self.yf, self.avg_vol, self.shares, self.eps = yf, avg_vol, shares, eps
        self.blurb, self.region, self.unit = blurb, region, unit
        self.lpe, self.lcap, self.ldiv = None, None, None   # live fundamentals
        self.ext = None                               # extended-hours quote (CNBC)
        rng = random.Random(zlib.crc32(symbol.encode()))
        self.prev_close = round(base * (1 + rng.uniform(-0.018, 0.018)), dec)
        self.open = round(self.prev_close * (1 + rng.uniform(-0.005, 0.005)), dec)
        self.px = round(self.open * (1 + rng.uniform(-0.004, 0.004)), dec)
        self.high = max(self.px, self.open, self.prev_close) * (1 + rng.uniform(0, 0.004))
        self.low = min(self.px, self.open, self.prev_close) * (1 - rng.uniform(0, 0.004))
        self.high = round(self.high, dec); self.low = round(self.low, dec)
        self.volume = int(avg_vol * _session_fraction() * rng.uniform(0.7, 1.1)) if avg_vol else 0
        self.vwap = round((self.high + self.low + 2 * self.px) / 4, dec)
        self.ts = time.time()
        self.source = "sim"
        self._mu = rng.uniform(-0.15, 0.20)          # annual drift
        self._drets = None                            # 1300 daily log-returns
        self._imul = None                             # intraday minute multipliers
        self._live_hist = None                        # (ts, bars) from yahoo


def _add(*args, **kw):
    ins = Instrument(*args, **kw)
    UNIVERSE[ins.symbol] = ins
    return ins


def E(sym, name, sector, exch, base, vol, avgvol, shares, eps, dec, yf=None, blurb=""):
    """Equity: 'AAPL US Equity'"""
    suf = sym.split()[-2] if len(sym.split()) > 2 else "US"
    ccy = CCY_BY_SUFFIX.get(suf, "USD")
    if not yf:
        t = sym.split()[0]
        yf = t + YF_SUFFIX.get(suf, "")
    if suf == "HK":
        yf = sym.split()[0].zfill(4) + ".HK"
    return _add(sym, name, "eq", sector, exch, ccy, base, vol, dec, yf,
                avg_vol=avgvol, shares=shares, eps=eps, blurb=blurb)


def I(sym, name, region, base, vol, dec, yf, ccy="USD"):
    return _add(sym, name, "idx", "Index", exch_for_idx(sym), ccy, base, vol, dec, yf,
                region=region)


def exch_for_idx(sym):
    return {"SPX": "SPX", "INDU": "NYSE", "CCMP": "NASDAQ", "RTY": "NYSE",
            "VIX": "CBOE", "NKY": "TSE", "HSI": "HKEX", "UKX": "LSE",
            "DAX": "XETRA", "CAC": "EURONEXT"}.get(sym.split()[0], "-")


def F(sym, name, base, vol, dec, yf=None):
    code = sym.split()[0][:3]
    if code != "USD":
        _BY_CODE[code] = sym
    elif len(sym.split()[0]) >= 6:
        _BY_CODE[sym.split()[0][3:]] = sym    # USDXXX -> reverse code XXX
    return _add(sym, name, "fx", "Currency", "FX", "USD", base, vol, dec, yf)


def C(sym, name, unit, base, vol, dec, yf):
    return _add(sym, name, "cmd", "Commodity", "COMDTY", "USD", base, vol, dec, yf, unit=unit)


def X(sym, name, base, vol, dec, yf):
    return _add(sym, name, "crypto", "Cryptocurrency", "CRYPTO", "USD", base, vol, dec, yf)


def R(sym, name, base, vol):
    return _add(sym, name, "rate", "Government", "GOVT", "PCT", base, vol, 3, None,
                unit="YIELD")


# --- US equities ------------------------------------------------------------
E("AAPL US Equity", "Apple Inc", "Technology", "NASDAQ GS", 255.40, 0.24, 54_000_000, 14_950_000_000, 6.95, 2, "AAPL", "Designs and sells consumer electronics, software and services, including iPhone, Mac and the App Store.")
E("MSFT US Equity", "Microsoft Corp", "Technology", "NASDAQ GS", 502.30, 0.22, 21_000_000, 7_430_000_000, 12.10, 2, "MSFT", "Develops software, cloud services and devices; owns Azure, Windows, Office and Xbox.")
E("NVDA US Equity", "NVIDIA Corp", "Technology", "NASDAQ GS", 186.50, 0.45, 210_000_000, 24_400_000_000, 4.10, 2, "NVDA", "Designs GPUs and full-stack accelerated computing platforms for AI, datacenter and gaming.")
E("AMZN US Equity", "Amazon.com Inc", "Consumer Discretionary", "NASDAQ GS", 231.80, 0.28, 39_000_000, 10_600_000_000, 5.90, 2, "AMZN", "E-commerce, cloud computing (AWS), digital advertising and devices.")
E("GOOGL US Equity", "Alphabet Inc-CL A", "Communication Services", "NASDAQ GS", 286.10, 0.25, 25_000_000, 12_200_000_000, 8.45, 2, "GOOGL", "Parent of Google: search, YouTube, Android, Google Cloud and Waymo.")
E("META US Equity", "Meta Platforms Inc", "Communication Services", "NASDAQ GS", 718.40, 0.30, 14_000_000, 2_520_000_000, 24.60, 2, "META", "Operates Facebook, Instagram, WhatsApp and Threads; invests heavily in AI and Reality Labs.")
E("TSLA US Equity", "Tesla Inc", "Consumer Discretionary", "NASDAQ GS", 421.60, 0.55, 95_000_000, 3_470_000_000, 3.05, 2, "TSLA", "Electric vehicles, energy storage, solar and autonomy software (FSD).")
E("AVGO US Equity", "Broadcom Inc", "Technology", "NASDAQ GS", 331.20, 0.32, 22_000_000, 4_680_000_000, 3.30, 2, "AVGO", "Semiconductors, networking and infrastructure software (VMware).")
E("JPM US Equity", "JPMorgan Chase & Co", "Financials", "NYSE", 301.40, 0.22, 8_500_000, 2_790_000_000, 19.80, 2, "JPM", "Global systemically important bank: consumer banking, IB, asset management.")
E("V US Equity", "Visa Inc", "Financials", "NYSE", 351.70, 0.20, 5_800_000, 1_930_000_000, 10.40, 2, "V", "Operates the world's largest retail electronic payments network.")
E("MA US Equity", "Mastercard Inc", "Financials", "NYSE", 542.80, 0.20, 2_400_000, 910_000_000, 15.90, 2, "MA", "Payments technology company connecting consumers, issuers and merchants.")
E("UNH US Equity", "UnitedHealth Group Inc", "Health Care", "NYSE", 341.20, 0.22, 3_100_000, 925_000_000, 24.70, 2, "UNH", "Health insurance and services through UnitedHealthcare and Optum.")
E("JNJ US Equity", "Johnson & Johnson", "Health Care", "NYSE", 191.60, 0.15, 7_400_000, 2_410_000_000, 8.20, 2, "JNJ", "Pharmaceuticals ( Innovative Medicine ) and medical devices.")
E("WMT US Equity", "Walmart Inc", "Consumer Staples", "NYSE", 104.90, 0.18, 16_000_000, 8_050_000_000, 2.55, 2, "WMT", "World's largest retailer by revenue; e-commerce and Sam's Club.")
E("XOM US Equity", "Exxon Mobil Corp", "Energy", "NYSE", 117.60, 0.22, 15_000_000, 4_400_000_000, 7.85, 2, "XOM", "Integrated oil and gas: upstream, product solutions and low carbon.")
E("PG US Equity", "Procter & Gamble Co", "Consumer Staples", "NYSE", 164.30, 0.14, 6_200_000, 2_360_000_000, 6.75, 2, "PG", "Consumer goods: Tide, Pampers, Gillette, Crest and more.")
E("HD US Equity", "Home Depot Inc", "Consumer Discretionary", "NYSE", 388.90, 0.22, 3_400_000, 995_000_000, 14.60, 2, "HD", "Largest home improvement retailer in the US.")
E("COST US Equity", "Costco Wholesale Corp", "Consumer Staples", "NASDAQ GS", 928.40, 0.20, 2_100_000, 443_000_000, 18.10, 2, "COST", "Membership warehouse clubs; low-margin, high-volume retail.")
E("ORCL US Equity", "Oracle Corp", "Technology", "NYSE", 244.70, 0.28, 9_800_000, 2_800_000_000, 6.10, 2, "ORCL", "Database software and Oracle Cloud Infrastructure (OCI), focused on AI workloads.")
E("DIS US Equity", "Walt Disney Co", "Communication Services", "NYSE", 114.20, 0.24, 10_500_000, 1_810_000_000, 5.30, 2, "DIS", "Media and entertainment: studios, Disney+, ESPN, parks.")
E("NFLX US Equity", "Netflix Inc", "Communication Services", "NASDAQ GS", 1148.30, 0.30, 2_900_000, 425_000_000, 26.40, 2, "NFLX", "Streaming entertainment with 300m+ memberships worldwide.")
E("AMD US Equity", "Advanced Micro Devices", "Technology", "NASDAQ GS", 164.90, 0.42, 44_000_000, 1_620_000_000, 3.60, 2, "AMD", "CPUs, GPUs and adaptive computing; EPYC and Instinct accelerators.")
E("INTC US Equity", "Intel Corp", "Technology", "NASDAQ GS", 36.40, 0.40, 60_000_000, 4_280_000_000, -0.75, 2, "INTC", "Semiconductor manufacturer; foundry strategy and AI PC cycle.")
E("BA US Equity", "Boeing Co", "Industrials", "NYSE", 209.80, 0.32, 6_800_000, 755_000_000, -2.10, 2, "BA", "Commercial airplanes, defense, space and security.")
E("GS US Equity", "Goldman Sachs Group", "Financials", "NYSE", 719.50, 0.24, 1_800_000, 310_000_000, 42.10, 2, "GS", "Investment banking, trading, asset and wealth management.")
E("MS US Equity", "Morgan Stanley", "Financials", "NYSE", 149.80, 0.24, 4_600_000, 1_620_000_000, 8.95, 2, "MS", "Wealth and investment management, institutional securities.")
E("C US Equity", "Citigroup Inc", "Financials", "NYSE", 84.60, 0.26, 12_000_000, 1_870_000_000, 7.20, 2, "C", "Global bank with consumer and institutional franchises.")
E("BAC US Equity", "Bank of America Corp", "Financials", "NYSE", 51.80, 0.25, 32_000_000, 7_620_000_000, 3.55, 2, "BAC", "Consumer banking, GWIM and global banking arm.")
E("KO US Equity", "Coca-Cola Co", "Consumer Staples", "NYSE", 70.30, 0.14, 12_500_000, 4_310_000_000, 2.35, 2, "KO", "Non-alcoholic beverages sold in 200+ countries.")
E("PEP US Equity", "PepsiCo Inc", "Consumer Staples", "NASDAQ GS", 146.20, 0.15, 5_400_000, 1_370_000_000, 7.10, 2, "PEP", "Snacks (Frito-Lay) and beverages worldwide.")
E("MCD US Equity", "McDonald's Corp", "Consumer Discretionary", "NYSE", 302.40, 0.16, 2_600_000, 716_000_000, 11.90, 2, "MCD", "Global foodservice retailer with 40,000+ restaurants.")
E("NKE US Equity", "NIKE Inc", "Consumer Discretionary", "NYSE", 68.90, 0.26, 9_500_000, 1_480_000_000, 2.85, 2, "NKE", "Athletic footwear, apparel and equipment; Jordan brand.")
E("CVX US Equity", "Chevron Corp", "Energy", "NYSE", 164.80, 0.21, 8_200_000, 1_970_000_000, 6.45, 2, "CVX", "Integrated energy: upstream, downstream, chemicals.")
E("PFE US Equity", "Pfizer Inc", "Health Care", "NYSE", 25.60, 0.20, 28_000_000, 5_670_000_000, 1.70, 2, "PFE", "Biopharmaceutical company across oncology, vaccines and internal medicine.")
E("MRK US Equity", "Merck & Co Inc", "Health Care", "NYSE", 94.30, 0.19, 9_000_000, 2_520_000_000, 6.60, 2, "MRK", "Keytruda franchise, animal health and pipeline.")
E("ABBV US Equity", "AbbVie Inc", "Health Care", "NYSE", 196.40, 0.19, 6_100_000, 1_770_000_000, 10.30, 2, "ABBV", "Immunology (Humira, Skyrizi), aesthetics and neuroscience.")
E("T US Equity", "AT&T Inc", "Communication Services", "NYSE", 28.40, 0.19, 26_000_000, 7_180_000_000, 1.95, 2, "T", "Telecom: 5G wireless and fiber broadband in the US.")
E("VZ US Equity", "Verizon Communications", "Communication Services", "NYSE", 42.10, 0.17, 14_000_000, 4_210_000_000, 4.60, 2, "VZ", "Wireless, fiber and media services in the US.")
E("CRM US Equity", "Salesforce Inc", "Technology", "NYSE", 249.60, 0.28, 5_200_000, 960_000_000, 6.60, 2, "CRM", "Customer relationship management software and Agentforce AI.")
E("ADBE US Equity", "Adobe Inc", "Technology", "NASDAQ GS", 381.20, 0.26, 2_400_000, 425_000_000, 15.40, 2, "ADBE", "Creative Cloud, Document Cloud and Experience Cloud.")
E("QCOM US Equity", "QUALCOMM Inc", "Technology", "NASDAQ GS", 164.30, 0.28, 4_600_000, 1_090_000_000, 11.80, 2, "QCOM", "Mobile chipsets, RF front-end and automotive/IoT platforms.")
E("TXN US Equity", "Texas Instruments Inc", "Technology", "NASDAQ GS", 196.80, 0.22, 3_900_000, 910_000_000, 8.30, 2, "TXN", "Analog and embedded processing semiconductors.")
E("CAT US Equity", "Caterpillar Inc", "Industrials", "NYSE", 481.60, 0.24, 1_900_000, 480_000_000, 20.10, 2, "CAT", "Construction and mining equipment, engines, turbines.")
E("GE US Equity", "GE Aerospace", "Industrials", "NYSE", 261.30, 0.26, 2_800_000, 1_080_000_000, 5.95, 2, "GE", "Jet engines and services for commercial and military aviation.")
E("F US Equity", "Ford Motor Co", "Consumer Discretionary", "NYSE", 12.10, 0.34, 42_000_000, 3_900_000_000, 1.05, 2, "F", "Automaker: Ford Blue, Model e and Pro.")
E("GM US Equity", "General Motors Co", "Consumer Discretionary", "NYSE", 54.70, 0.32, 9_800_000, 1_000_000_000, 8.90, 2, "GM", "Automaker: Chevrolet, GMC, Cadillac; Cruise autonomy stake.")
E("SBUX US Equity", "Starbucks Corp", "Consumer Discretionary", "NASDAQ GS", 88.40, 0.25, 7_800_000, 1_130_000_000, 3.05, 2, "SBUX", "Global coffee retailer with 40,000+ stores.")
E("TGT US Equity", "Target Corp", "Consumer Discretionary", "NYSE", 104.60, 0.25, 5_600_000, 458_000_000, 7.95, 2, "TGT", "General merchandise retailer with 1,950+ US stores.")
E("UBER US Equity", "Uber Technologies Inc", "Industrials", "NYSE", 89.70, 0.30, 14_000_000, 2_070_000_000, 5.20, 2, "UBER", "Ride-hailing, delivery and freight platform.")
E("ABNB US Equity", "Airbnb Inc", "Consumer Discretionary", "NASDAQ GS", 134.20, 0.30, 4_800_000, 630_000_000, 4.30, 2, "ABNB", "Global marketplace for lodging and experiences.")
E("PLTR US Equity", "Palantir Technologies", "Technology", "NASDAQ GS", 74.80, 0.55, 48_000_000, 2_350_000_000, 0.42, 2, "PLTR", "Data analytics platforms (Gotham, Foundry) for government and enterprise.")
E("COIN US Equity", "Coinbase Global Inc", "Financials", "NASDAQ GS", 302.40, 0.60, 9_100_000, 252_000_000, 6.10, 2, "COIN", "Cryptocurrency exchange and custody, USDC partner.")
E("BABA US Equity", "Alibaba Group Hldg", "Consumer Discretionary", "NYSE", 116.40, 0.35, 14_000_000, 2_390_000_000, 8.30, 2, "BABA", "Chinese e-commerce, cloud and logistics (Taobao, Tmall, AliCloud).")
E("PYPL US Equity", "PayPal Holdings Inc", "Financials", "NASDAQ GS", 70.20, 0.30, 8_900_000, 1_000_000_000, 4.55, 2, "PYPL", "Digital payments: PayPal, Venmo, Braintree.")
E("IBM US Equity", "International Business Machines", "Technology", "NYSE", 241.80, 0.20, 3_100_000, 925_000_000, 9.40, 2, "IBM", "Hybrid cloud, AI (watsonx), consulting and mainframes.")
E("LMT US Equity", "Lockheed Martin Corp", "Industrials", "NYSE", 482.10, 0.20, 1_400_000, 235_000_000, 27.40, 2, "LMT", "Defense contractor: aeronautics, missiles, space, rotary.")
E("RTX US Equity", "RTX Corp", "Industrials", "NYSE", 152.30, 0.22, 5_100_000, 1_330_000_000, 4.95, 2, "RTX", "Aerospace and defense: Pratt & Whitney, Collins, Raytheon.")

# --- International equities -------------------------------------------------
E("ASML NA Equity", "ASML Holding NV", "Technology", "AEX", 948.60, 0.30, 1_500_000, 393_000_000, 22.40, 2, None, "Monopoly maker of EUV lithography systems for chipmakers.")
E("MC FP Equity", "LVMH", "Consumer Discretionary", "EURONEXT PARIS", 642.30, 0.26, 480_000, 500_000_000, 30.10, 2, None, "Luxury goods: Louis Vuitton, Dior, Moet Hennessy.")
E("TTE FP Equity", "TotalEnergies SE", "Energy", "EURONEXT PARIS", 61.40, 0.22, 4_100_000, 2_300_000_000, 7.60, 2, None, "Integrated energy company; LNG growth focus.")
E("SIE GY Equity", "Siemens AG", "Industrials", "XETRA", 196.80, 0.22, 1_500_000, 790_000_000, 11.10, 2, None, "Industrial technology: automation, mobility, healthineers stake.")
E("SAP GY Equity", "SAP SE", "Technology", "XETRA", 242.40, 0.24, 1_700_000, 1_170_000_000, 6.20, 2, None, "Enterprise software; S/4HANA cloud migration cycle.")
E("BMW GY Equity", "BMW AG", "Consumer Discretionary", "XETRA", 84.20, 0.28, 2_400_000, 660_000_000, 8.10, 2, None, "Premium automaker: BMW, MINI, Rolls-Royce.")
E("SHEL LN Equity", "Shell plc", "Energy", "LSE", 2684.0, 0.20, 4_300_000, 6_100_000_000, 245.0, 2, None, "Integrated energy major; capital returns program.")
E("HSBA LN Equity", "HSBC Holdings plc", "Financials", "LSE", 752.40, 0.20, 12_000_000, 17_900_000_000, 62.0, 2, None, "Asia-focussed global banking group.")
E("AZN LN Equity", "AstraZeneca plc", "Health Care", "LSE", 11420.0, 0.19, 2_600_000, 1_550_000_000, 460.0, 2, None, "Biopharmaceuticals: oncology, CVRM, respiratory.")
E("NESN SW Equity", "Nestle SA", "Consumer Staples", "SIX", 78.40, 0.14, 5_400_000, 2_590_000_000, 3.35, 2, None, "World's largest food and beverage company.")
E("NOVOB DC Equity", "Novo Nordisk B", "Health Care", "NASDAQ COPENHAGEN", 322.60, 0.28, 6_500_000, 4_450_000_000, 8.90, 2, None, "Diabetes and obesity care; Ozempic/Wegovy maker.")
E("700 HK Equity", "Tencent Holdings Ltd", "Communication Services", "HKEX", 521.00, 0.30, 12_000_000, 9_190_000_000, 24.80, 2, None, "WeChat, gaming, fintech and cloud in China.")
E("9988 HK Equity", "Alibaba Group Hldg Ltd", "Consumer Discretionary", "HKEX", 121.60, 0.34, 32_000_000, 19_100_000_000, 6.90, 2, None, "Chinese e-commerce and cloud, dual primary listing.")
E("6758 JT Equity", "Sony Group Corp", "Technology", "TSE", 3245.0, 0.26, 6_200_000, 6_050_000_000, 248.0, 2, None, "Gaming (PlayStation), sensors, music, pictures, financials.")
E("7203 JT Equity", "Toyota Motor Corp", "Consumer Discretionary", "TSE", 2814.0, 0.22, 11_000_000, 13_400_000_000, 195.0, 2, None, "World's largest automaker; hybrid leadership.")
E("005930 KS Equity", "Samsung Electronics Co Ltd", "Technology", "KOREA EXCHANGE", 74800.0, 0.30, 9_000_000, 5_920_000_000, 5960.0, 0, None, "Memory, displays, smartphones; HBM AI memory cycle.")
E("BHP AU Equity", "BHP Group Ltd", "Materials", "ASX", 41.80, 0.24, 9_500_000, 5_080_000_000, 2.10, 2, None, "World's largest miner: iron ore, copper, coal.")
E("CBA AU Equity", "Commonwealth Bank of Australia", "Financials", "ASX", 158.40, 0.18, 3_200_000, 1_690_000_000, 5.35, 2, None, "Australia's largest retail bank.")
E("RELIANCE IN Equity", "Reliance Industries Ltd", "Energy", "NSE INDIA", 1452.0, 0.24, 8_500_000, 13_500_000_000, 68.0, 2, None, "Refining, petrochemicals, retail and Jio telecom.")
E("TSM US Equity", "Taiwan Semiconductor ADR", "Technology", "NYSE", 212.40, 0.30, 12_000_000, 5_190_000_000, 8.70, 2, "TSM", "World's leading semiconductor foundry (2nm ramp).")

# --- Preferred stock (SIM — no free live feed) ------------------------------
# eps tuned so the est. dividend yield lands at a preferred-like 6-7%
E("BAC-PD US Equity", "BofA Corp Pfd Series D", "Preferred Stock", "NYSE", 25.30, 0.06, 420_000, 38_000_000, 3.66, 2, None, "Bank of America perpetual preferred, 5.875% fixed-to-floating.")
E("JPM-PB US Equity", "JPMorgan Pfd Series B", "Preferred Stock", "NYSE", 26.10, 0.05, 380_000, 30_000_000, 3.85, 2, None, "JPMorgan Chase perpetual preferred, floating-rate leg.")
E("GS-PA US Equity", "Goldman Pfd Series A", "Preferred Stock", "NYSE", 24.80, 0.07, 260_000, 14_000_000, 3.60, 2, None, "Goldman Sachs perpetual preferred, 5.5% coupon.")
E("SO-PD US Equity", "Southern Co Pfd Series D", "Preferred Stock", "NYSE", 26.70, 0.04, 150_000, 9_000_000, 3.95, 2, None, "Southern Company utility preferred, investment-grade.")
E("DUK-PC US Equity", "Duke Energy Pfd Series C", "Preferred Stock", "NYSE", 25.60, 0.04, 120_000, 8_500_000, 3.78, 2, None, "Duke Energy perpetual preferred, 5.75% coupon.")
E("KEY-IJ US Equity", "KeyCorp Pfd Series I", "Preferred Stock", "NYSE", 24.40, 0.09, 640_000, 46_000_000, 3.52, 2, None, "KeyCorp preferred, higher beta among bank preferreds.")

# --- ETFs (live quotes via CNBC; daily history via Nasdaq assetclass=etf) ---
E("SPY US Equity", "SPDR S&P 500 ETF Trust", "ETF", "ARCA", 605.40, 0.12, 70_000_000, 970_000_000, 0, 2, None, "Tracks the S&P 500 — the most liquid ETF in the world.")
E("QQQ US Equity", "Invesco QQQ Trust", "ETF", "NASDAQ GS", 520.80, 0.15, 52_000_000, 640_000_000, 0, 2, None, "Tracks the Nasdaq-100.")
E("VOO US Equity", "Vanguard S&P 500 ETF", "ETF", "ARCA", 560.20, 0.12, 5_000_000, 560_000_000, 0, 2, None, "Vanguard's S&P 500 fund.")
E("IWM US Equity", "iShares Russell 2000 ETF", "ETF", "ARCA", 241.30, 0.16, 28_000_000, 590_000_000, 0, 2, None, "Tracks US small caps.")
E("DIA US Equity", "SPDR Dow Jones Indl Avg ETF", "ETF", "ARCA", 462.10, 0.11, 3_500_000, 110_000_000, 0, 2, None, "Tracks the Dow Jones Industrial Average.")
E("TLT US Equity", "iShares 20+ Year Treasury Bond", "ETF", "ARCA", 86.40, 0.10, 36_000_000, 1_000_000_000, 0, 2, None, "Long-duration Treasuries — the duration squeeze vehicle.")
E("GLD US Equity", "SPDR Gold Shares", "ETF", "ARCA", 252.30, 0.13, 8_000_000, 460_000_000, 0, 2, None, "Physically backed gold.")
E("SLV US Equity", "iShares Silver Trust", "ETF", "ARCA", 28.60, 0.15, 16_000_000, 560_000_000, 0, 2, None, "Physically backed silver.")
E("EEM US Equity", "iShares MSCI Emerging Mkts ETF", "ETF", "ARCA", 46.20, 0.15, 38_000_000, 380_000_000, 0, 2, None, "Broad emerging markets.")
E("XLE US Equity", "Energy Select Sector SPDR", "ETF", "ARCA", 91.80, 0.17, 24_000_000, 480_000_000, 0, 2, None, "US energy sector.")
E("XLF US Equity", "Financial Select Sector SPDR", "ETF", "ARCA", 51.40, 0.14, 42_000_000, 3_300_000_000, 0, 2, None, "US financials sector.")
E("SMH US Equity", "VanEck Semiconductor ETF", "ETF", "NASDAQ GS", 281.50, 0.22, 7_000_000, 175_000_000, 0, 2, None, "Semiconductor complex.")
E("ARKK US Equity", "ARK Innovation ETF", "ETF", "ARCA", 67.90, 0.35, 11_000_000, 240_000_000, 0, 2, None, "Disruptive innovation — high-beta momentum favorite.")

# --- High-profile retail / growth names (live via CNBC) ---------------------
E("PLUG US Equity", "Plug Power Inc", "Industrials", "NASDAQ GM", 2.50, 0.65, 60_000_000, 950_000_000, -1.85, 3, None, "Hydrogen fuel-cell systems; high-volatility clean-energy name.")
E("NIO US Equity", "NIO Inc ADR", "Consumer Discretionary", "NYSE", 4.80, 0.60, 45_000_000, 2_100_000_000, -0.75, 3, None, "Chinese EV maker with battery-swap network.")
E("LCID US Equity", "Lucid Group Inc", "Consumer Discretionary", "NASDAQ GS", 2.40, 0.70, 40_000_000, 3_300_000_000, -2.80, 3, None, "Luxury electric vehicles (Air, Gravity).")
E("RIVN US Equity", "Rivian Automotive Inc", "Consumer Discretionary", "NASDAQ GS", 13.50, 0.55, 35_000_000, 1_150_000_000, -3.20, 3, None, "Electric trucks and vans (R1T, R1S, EDV).")
E("SOFI US Equity", "SoFi Technologies Inc", "Financials", "NASDAQ GS", 15.80, 0.50, 45_000_000, 1_100_000_000, 0.05, 3, None, "Digital personal-finance bank (lending, investing).")
E("HOOD US Equity", "Robinhood Markets Inc", "Financials", "NASDAQ GS", 38.00, 0.50, 20_000_000, 880_000_000, 0.65, 2, None, "Commission-free retail brokerage with crypto arm.")
E("SNAP US Equity", "Snap Inc Class A", "Communication Services", "NYSE", 11.20, 0.55, 25_000_000, 1_700_000_000, 0.05, 3, None, "Snapchat — camera and social messaging platform.")
E("MARA US Equity", "MARA Holdings Inc", "Technology", "NASDAQ GS", 22.00, 0.80, 30_000_000, 350_000_000, 3.50, 2, None, "Digital-asset miner; large bitcoin treasury.")
E("RIOT US Equity", "Riot Platforms Inc", "Technology", "NASDAQ GS", 12.00, 0.75, 20_000_000, 500_000_000, -0.40, 3, None, "Bitcoin mining and data-center hosting.")
E("CLSK US Equity", "CleanSpark Inc", "Technology", "NASDAQ GS", 12.50, 0.80, 15_000_000, 320_000_000, -0.30, 3, None, "Bitcoin miner with low-cost energy portfolio.")
E("SOUN US Equity", "SoundHound AI Inc", "Technology", "NASDAQ GS", 8.50, 0.70, 25_000_000, 400_000_000, -0.12, 3, None, "Voice-AI and audio recognition platform.")
E("IONQ US Equity", "IonQ Inc", "Technology", "NYSE", 38.00, 0.70, 20_000_000, 260_000_000, -0.80, 2, None, "Trapped-ion quantum computing company.")
E("RGTI US Equity", "Rigetti Computing Inc", "Technology", "NASDAQ GS", 14.00, 0.85, 25_000_000, 280_000_000, -1.20, 3, None, "Superconducting quantum-computing systems.")
E("ACHR US Equity", "Archer Aviation Inc", "Industrials", "NYSE", 9.50, 0.70, 20_000_000, 470_000_000, -1.50, 3, None, "eVTOL air-taxi developer (Midnight).")
E("JOBY US Equity", "Joby Aviation Inc", "Industrials", "NYSE", 8.20, 0.65, 12_000_000, 800_000_000, -1.80, 3, None, "Electric vertical takeoff and landing aircraft.")
E("DKNG US Equity", "DraftKings Inc", "Consumer Discretionary", "NASDAQ GS", 38.00, 0.45, 12_000_000, 500_000_000, 0.65, 2, None, "Online sports betting and daily fantasy sports.")
E("PDD US Equity", "PDD Holdings Inc ADR", "Consumer Discretionary", "NASDAQ GS", 130.00, 0.40, 8_000_000, 1_400_000_000, 8.50, 2, "PDD", "Temu and Pinduoduo parent.")
E("SHOP US Equity", "Shopify Inc", "Technology", "NYSE", 110.00, 0.45, 10_000_000, 1_300_000_000, 1.20, 2, None, "E-commerce platform for merchants.")
E("XYZ US Equity", "Block Inc", "Financials", "NYSE", 38.00, 0.50, 12_000_000, 620_000_000, 0.85, 2, None, "Square seller ecosystem and Cash App (formerly SQ).")
E("GME US Equity", "GameStop Corp", "Consumer Discretionary", "NYSE", 22.00, 0.85, 12_000_000, 450_000_000, 0.15, 2, None, "Video-game retailer turned meme-stock icon.")

# --- Indices ----------------------------------------------------------------
I("SPX Index", "S&P 500 Index", "AMERICAS", 6812.40, 0.16, 2, "^GSPC")
I("INDU Index", "Dow Jones Industrial Avg", "AMERICAS", 47218.0, 0.15, 0, "^DJI")
I("CCMP Index", "Nasdaq Composite Index", "AMERICAS", 22641.0, 0.19, 0, "^IXIC")
I("RTY Index", "Russell 2000 Index", "AMERICAS", 2468.30, 0.21, 2, "^RUT")
I("VIX Index", "CBOE Volatility Index", "AMERICAS", 16.85, 0.90, 2, "^VIX")
I("TSX Index", "S&P/TSX Composite Index", "AMERICAS", 27412.0, 0.14, 2, "^GSPTSE", "CAD")
I("IBOV Index", "Ibovespa Brazil Index", "AMERICAS", 141380.0, 0.24, 0, "^BVSP", "BRL")
I("MEXBOL Index", "S&P/BMV IPC Index", "AMERICAS", 58420.0, 0.18, 0, "^MXX", "MXN")
I("UKX Index", "FTSE 100 Index", "EMEA", 8934.20, 0.14, 2, "^FTSE", "GBp")
I("DAX Index", "DAX Index", "EMEA", 24218.0, 0.17, 2, "^GDAXI", "EUR")
I("CAC Index", "CAC 40 Index", "EMEA", 7926.40, 0.16, 2, "^FCHI", "EUR")
I("SX5E Index", "Euro Stoxx 50 Pr", "EMEA", 5568.90, 0.17, 2, "^STOXX50E", "EUR")
I("SMI Index", "Swiss Market Index", "EMEA", 12146.0, 0.13, 2, "^SSMI", "CHF")
I("IBEX Index", "IBEX 35 Index", "EMEA", 13648.0, 0.17, 0, "^IBEX", "EUR")
I("NKY Index", "Nikkei 225", "ASIA PACIFIC", 45218.0, 0.19, 2, "^N225", "JPY")
I("HSI Index", "Hang Seng Index", "ASIA PACIFIC", 26148.0, 0.22, 2, "^HSI", "HKD")
I("SHCOMP Index", "Shanghai SE Composite", "ASIA PACIFIC", 3912.60, 0.19, 2, "000001.SS", "CNY")
I("KOSPI Index", "KOSPI Index", "ASIA PACIFIC", 3642.80, 0.18, 2, "^KS11", "KRW")
I("TWSE Index", "Taiwan Weighted Index", "ASIA PACIFIC", 23218.0, 0.19, 0, "^TWII", "TWD")
I("SENSEX Index", "S&P BSE Sensex", "ASIA PACIFIC", 82146.0, 0.17, 2, "^BSESN", "INR")
I("AS51 Index", "S&P/ASX 200 Index", "ASIA PACIFIC", 8842.60, 0.14, 2, "^AXJO", "AUD")

# --- FX ---------------------------------------------------------------------
F("EURUSD Curncy", "Euro Spot", 1.1648, 0.075, 4, "EURUSD=X")
F("GBPUSD Curncy", "British Pound Spot", 1.3442, 0.085, 4, "GBPUSD=X")
F("USDJPY Curncy", "Japanese Yen Spot", 149.42, 0.100, 3, "USDJPY=X")
F("USDCHF Curncy", "Swiss Franc Spot", 0.7952, 0.075, 4, "USDCHF=X")
F("AUDUSD Curncy", "Australian Dollar Spot", 0.6648, 0.105, 4, "AUDUSD=X")
F("NZDUSD Curncy", "New Zealand Dollar Spot", 0.6042, 0.11, 4, "NZDUSD=X")
F("USDCAD Curncy", "Canadian Dollar Spot", 1.3652, 0.07, 4, "USDCAD=X")
F("USDCNH Curncy", "Offshore Yuan Spot", 7.0824, 0.05, 4, "USDCNH=X")
F("USDMXN Curncy", "Mexican Peso Spot", 18.314, 0.13, 4, "USDMXN=X")
F("USDTRY Curncy", "Turkish Lira Spot", 42.610, 0.20, 3)
F("EURJPY Curncy", "Euro/Yen Cross", 174.06, 0.11, 3, "EURJPY=X")
F("EURGBP Curncy", "Euro/Pound Cross", 0.8664, 0.06, 4, "EURGBP=X")
F("DXY Curncy", "Dollar Index Spot", 97.58, 0.06, 3, "DX-Y.NYB")

# --- Commodities ------------------------------------------------------------
C("CL1 Comdty", "WTI Crude Oil (NYM)", "USD/bbl", 64.58, 0.35, 2, "CL=F")
C("CO1 Comdty", "Brent Crude Oil (ICE)", "USD/bbl", 68.42, 0.34, 2, "BZ=F")
C("NG1 Comdty", "Natural Gas (NYM)", "USD/MMBtu", 3.38, 0.55, 3, "NG=F")
C("GC1 Comdty", "Gold 100 OZ (CMX)", "USD/t oz", 3862.40, 0.16, 2, "GC=F")
C("SI1 Comdty", "Silver (CMX)", "USD/t oz", 47.36, 0.32, 3, "SI=F")
C("HG1 Comdty", "Copper (CMX)", "USD/lb", 5.142, 0.28, 3, "HG=F")
C("PL1 Comdty", "Platinum (NYM)", "USD/t oz", 1612.00, 0.27, 2, "PL=F")
C("ZW1 Comdty", "Wheat (CBT)", "USc/bu", 546.25, 0.28, 2, "ZW=F")
C("ZC1 Comdty", "Corn (CBT)", "USc/bu", 428.50, 0.25, 2, "ZC=F")

# --- Crypto -----------------------------------------------------------------
X("XBTUSD Curncy", "Bitcoin", 112450.0, 0.50, 0, "BTC-USD")
X("ETHUSD Curncy", "Ether", 4218.0, 0.58, 1, "ETH-USD")

# --- Rates (sim only) -------------------------------------------------------
R("USGG3M Index", "US T-Bill 3M Yield", 3.912, 0.10)
R("USGG2YR Index", "US Treasury 2Y Yield", 3.614, 0.13)
R("USGG5YR Index", "US Treasury 5Y Yield", 3.718, 0.14)
R("USGG10YR Index", "US Treasury 10Y Yield", 4.024, 0.14)
R("USGG30YR Index", "US Treasury 30Y Yield", 4.582, 0.13)
R("GDBR10 Index", "German 10Y Bund Yield", 2.652, 0.14)
R("GUKG10 Index", "UK 10Y Gilt Yield", 4.548, 0.15)
R("GJGB10 Index", "Japan 10Y JGB Yield", 1.648, 0.16)
R("SOFR Index", "SOFR Overnight Rate", 4.320, 0.04)
R("EFFR Index", "Fed Funds Effective Rate", 4.330, 0.02)
R("USREPO Index", "Tri-Party Repo Overnight", 4.315, 0.06)
R("CP3M Index", "AA Commercial Paper 3M", 4.445, 0.07)
R("USIRP Index", "Fed Funds Target (upper)", 4.500, 0.005)

# ---------------------------------------------------------------------------
# Simulation: deterministic history
# ---------------------------------------------------------------------------

def _daily_returns(sym, n=1300):
    ins = UNIVERSE[sym]
    if ins._drets is None:
        rng = random.Random(zlib.crc32(("hist:" + sym).encode()))
        sigma = ins.vol / math.sqrt(252)
        mu = ins._mu / 252
        rets = []
        for _ in range(n):
            r = rng.gauss(mu, sigma)
            if rng.random() < 0.012:                 # earnings / event jumps
                r += rng.choice([-1, 1]) * rng.uniform(0.03, 0.09)
            rets.append(r)
        ins._drets = rets
    return ins._drets


def _daily_multipliers(sym, n=1300):
    """m[i] such that price_i = anchor * m[i], m[n-1] == 1."""
    rets = _daily_returns(sym, n)
    m = [0.0] * n
    acc = 0.0
    m[n - 1] = 1.0
    for i in range(n - 2, -1, -1):
        acc += rets[i + 1]
        m[i] = math.exp(-acc)
    return m


def sim_daily_bars(sym, n):
    """n most recent daily OHLCV bars, ending today, anchored to live px."""
    ins = UNIVERSE[sym]
    m = _daily_multipliers(sym)
    m = m[-n:]
    dates = weekday_dates(n)
    rng = random.Random(zlib.crc32(("vol:" + sym).encode()))
    bars = []
    prev_c = None
    for i, (d, mult) in enumerate(zip(dates, m)):
        c = ins.px * mult
        wig = c * ins.vol / math.sqrt(252) * 0.55
        o = (prev_c if prev_c is not None else c * (1 - rng.gauss(0, 0.004))) * (1 + rng.gauss(0, 0.002))
        h = max(o, c) + abs(rng.gauss(0, wig * 0.5))
        l = min(o, c) - abs(rng.gauss(0, wig * 0.5))
        v = int(ins.avg_vol * rng.uniform(0.6, 1.6)) if ins.avg_vol else int(1e6 * rng.uniform(0.5, 2))
        bars.append([d, round(o, ins.dec), round(h, ins.dec), round(l, ins.dec), round(c, ins.dec), v])
        prev_c = c
    return bars


def sim_intraday_bars(sym, minutes=1, sessions=1):
    """Intraday bars for the last `sessions` NY session(s), anchored to live px."""
    ins = UNIVERSE[sym]
    per = 390 // minutes
    total = per * sessions
    rng = random.Random(zlib.crc32(("intra:" + sym).encode()))
    sigma = ins.vol / math.sqrt(252 * 390 / minutes) * 1.15
    rets = [rng.gauss(0, sigma) for _ in range(total - 1)]
    cum, acc = [0.0], 0.0
    for r in rets:
        acc += r
        cum.append(acc)
    end = cum[-1] if total > 1 else 0.0
    k = math.log(max(ins.px, 1e-9) / max(ins.open, 1e-9)) - end
    # one open per session (weekends skipped), oldest first — a single t0 would
    # run 5D bars straight through nights/weekends and past "now"
    opens = [datetime.fromtimestamp(last_session_open(), ET)]
    while len(opens) < sessions:
        d = opens[-1] - timedelta(days=1)
        while d.weekday() >= 5:
            d -= timedelta(days=1)
        opens.append(d.replace(hour=9, minute=30, second=0, microsecond=0))
    opens.reverse()
    now_ts = datetime.now(ET).timestamp()
    bars = []
    prev_c = ins.open
    for i in range(total):
        s, b = divmod(i, per)
        ts = opens[s].timestamp() + b * minutes * 60
        if ts > now_ts:            # never emit bars from the future
            break
        c = ins.open * math.exp(cum[i] + k * (i / max(total - 1, 1)))
        w = 1 + 1.4 * (math.exp(-i / 70) + math.exp(-(total - i) / 70))
        wig = c * sigma * 0.5
        o = prev_c
        h = max(o, c) + abs(rng.gauss(0, wig))
        l = min(o, c) - abs(rng.gauss(0, wig))
        v = int(ins.avg_vol / per * rng.uniform(0.25, 1.6) * w) if ins.avg_vol else 1000
        bars.append([int(ts), round(o, ins.dec), round(h, ins.dec),
                     round(l, ins.dec), round(c, ins.dec), v])
        prev_c = c
    return bars


# ---------------------------------------------------------------------------
# Live anchor (Yahoo Finance chart API)
# ---------------------------------------------------------------------------

RANGE_MAP = {  # client range -> (yahoo range, interval)
    "1D": ("1d", "1m"), "5D": ("5d", "15m"), "1M": ("1mo", "1d"),
    "3M": ("3mo", "1d"), "6M": ("6mo", "1d"), "1Y": ("1y", "1d"),
    "2Y": ("2y", "1d"), "5Y": ("5y", "1wk"),
}

_quote_cache = {}     # yf_ticker -> (ts, meta)
_hist_cache = {}      # (yf_ticker, range) -> (ts, bars)
_fail = {}            # yf_ticker -> backoff-until timestamp


def _http_json(url, timeout=3.5):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json_loads(r.read(20_000_000).decode("utf-8", "replace"))


def json_loads(s):
    import json
    return json.loads(s)


_YAHOO = {"opener": None, "crumb": None, "ts": 0.0}   # cookie+crumb session
_yahoo_lock = threading.Lock()


def _yahoo_session():
    """Yahoo 429s anonymous API calls — do the fc.yahoo.com cookie handshake
    and fetch a crumb (valid ~1h). Best-effort; failures fall through."""
    if _YAHOO["crumb"] and time.time() - _YAHOO["ts"] < 1800:
        return _YAHOO
    with _yahoo_lock:                     # one handshake at a time, no stale overwrite
        if _YAHOO["crumb"] and time.time() - _YAHOO["ts"] < 1800:
            return _YAHOO
        import http.cookiejar
        jar = http.cookiejar.CookieJar()
        op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        op.addheaders = [("User-Agent", USER_AGENT)]
        try:
            try:
                op.open("https://fc.yahoo.com", timeout=5)   # 404s, but sets the cookie
            except Exception:
                pass
            crumb = op.open(urllib.request.Request(
                "https://query1.finance.yahoo.com/v1/test/getcrumb"), timeout=6).read().decode().strip()
            if crumb and 0 < len(crumb) < 64:
                _YAHOO["opener"], _YAHOO["crumb"], _YAHOO["ts"] = op, crumb, time.time()
        except Exception:
            pass
    return _YAHOO


def yf_fetch(yticker, yrange, interval):
    """Return list of bars [t,o,h,l,c,v] or raise. Cached with backoff on failure."""
    key = (yticker, yrange, interval)
    now = time.time()
    hit = _hist_cache.get(key)
    if hit and now - hit[0] < (60 if interval in ("1m", "15m") else 300):
        return hit[1]
    if _fail.get(yticker, 0) > now:
        raise RuntimeError("backoff")
    sess = _yahoo_session()
    crumb = sess.get("crumb")
    qs = (f"range={yrange}&interval={interval}&includePrePost=false"
          + (f"&crumb={urllib.parse.quote(crumb)}" if crumb else ""))
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.request.quote(yticker)}"
           f"?{qs}")
    try:
        if sess.get("opener"):
            with sess["opener"].open(urllib.request.Request(url), timeout=6) as r:
                data = json_loads(r.read(20_000_000).decode("utf-8", "replace"))
        else:
            data = _http_json(url)
        res = data["chart"]["result"][0]
        ts = res.get("timestamp") or []
        q = (res.get("indicators", {}).get("quote") or [{}])[0]
        o, h, l, c, v = (q.get(k) or [] for k in ("open", "high", "low", "close", "volume"))
        bars = []
        for i, t in enumerate(ts):
            try:
                cv = c[i]
                if cv is None:
                    continue
                bars.append([int(t), round(o[i] or cv, 6), round(h[i] or cv, 6),
                             round(l[i] or cv, 6), round(cv, 6), int(v[i] or 0)])
            except (IndexError, TypeError, ValueError):
                continue
        if not bars:
            raise RuntimeError("empty")
    except urllib.error.HTTPError as e:
        # 429: this IP is rate-limited — back the whole ticker off hard
        _fail[yticker] = now + (300 if e.code == 429 else 60)
        raise RuntimeError(f"yahoo {e.code}") from None
    except Exception:
        # covers HTTP errors AND unparseable/empty payloads: without the
        # backoff a dead ticker would refetch on every request forever
        _fail[yticker] = now + 60
        raise
    _hist_cache[key] = (now, bars)
    _fail.pop(yticker, None)
    return bars


def yf_anchor(sym):
    """Try to pull a live quote meta for a universe symbol. Returns dict or None."""
    ins = UNIVERSE.get(sym)
    if not ins or not ins.yf or DATA_MODE == "sim":
        return None
    now = time.time()
    hit = _quote_cache.get(ins.yf)
    if hit and now - hit[0] < 30:
        return hit[1]
    if _fail.get(ins.yf, 0) > now:
        return None
    try:
        url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.request.quote(ins.yf)}"
               f"?range=1d&interval=1d&includePrePost=false")
        data = _http_json(url)
        meta = data["chart"]["result"][0]["meta"]
        _quote_cache[ins.yf] = (now, meta)
        _fail.pop(ins.yf, None)
        return meta
    except Exception:
        _fail[ins.yf] = now + 45          # back off 45s after any failure
        return None


def apply_anchor(sym, meta):
    """Blend a live Yahoo anchor into an instrument (gentle convergence, no jumps)."""
    ins = UNIVERSE[sym]
    try:
        px = float(meta["regularMarketPrice"])
    except (KeyError, TypeError, ValueError):
        return
    if not px or px <= 0:
        return
    w = 0.35
    if ins.source == "sim":               # first anchor: adopt, reset session
        ins.px = round(px, ins.dec)
        ins.source = "live"
        pc = meta.get("chartPreviousClose") or meta.get("previousClose")
        if pc:
            ins.prev_close = round(float(pc), ins.dec)
        hi, lo = meta.get("regularMarketDayHigh"), meta.get("regularMarketDayLow")
        ins.high = round(float(hi), ins.dec) if hi else max(ins.high, ins.px)
        ins.low = round(float(lo), ins.dec) if lo else min(ins.low, ins.px)
        vol = meta.get("regularMarketVolume")
        if vol:
            ins.volume = int(vol)
        ins.open = ins.prev_close
        return
    ins.px = round(px, ins.dec) if LIVE_ONLY \
        else round(ins.px + (px - ins.px) * w, ins.dec)
    ins.high = max(ins.high, ins.px)
    ins.low = min(ins.low, ins.px)
    ins.source = "live"


# ---------------------------------------------------------------------------
# Tick engine
# ---------------------------------------------------------------------------

_lock = threading.RLock()
_burst_until = 0.0      # sim volatility burst window (economic releases)
_burst_mult = 1.0


def set_burst(mult=2.5, seconds=240):
    """Temporarily raise sim tick volatility (e.g. after a data release)."""
    global _burst_until, _burst_mult
    _burst_until = time.time() + seconds
    _burst_mult = max(1.0, float(mult))


def _burst():
    return _burst_mult if time.time() < _burst_until else 1.0


def _session_mult():
    """Market-hours damping: the sim tape breathes with the NY session."""
    now = datetime.now(ET)
    if now.weekday() >= 5:
        return 0.30
    m = now.hour * 60 + now.minute
    if 4 * 60 <= m < 9 * 60 + 30:
        return 0.60          # pre-market
    if 9 * 60 + 30 <= m < 16 * 60:
        return 1.00          # regular session
    if 16 * 60 <= m < 20 * 60:
        return 0.60          # after-hours
    return 0.30              # overnight


def session_info():
    """Current NYSE session label + seconds to the next transition."""
    now = datetime.now(ET)
    mins = now.hour * 60 + now.minute
    if now.weekday() >= 5:
        label = "WEEKEND"
        m = 24 * 60
    elif 4 * 60 <= mins < 9 * 60 + 30:
        label, m = "PRE-MKT", 9 * 60 + 30 - mins
    elif 9 * 60 + 30 <= mins < 16 * 60:
        label, m = "OPEN", 16 * 60 - mins
    elif 16 * 60 <= mins < 20 * 60:
        label, m = "AFTER-HRS", 20 * 60 - mins
    else:
        label, m = "CLOSED", 24 * 60 - mins
    return {"session": label, "mins_to_next": m, "mult": _session_mult()}


# --- factor model: market + sector shocks so names move together ------------
# (sector weight by kind; the rest of each instrument's risk is idiosyncratic)
_SECTOR_W = {"eq": 0.30, "fx": 0.40, "crypto": 0.60, "cmd": 0.40, "rate": 0.30}
_MARKET_W = {"eq": 0.45, "fx": 0.25, "crypto": 0.25, "cmd": 0.30, "rate": 0.20}
_CMD_SECTOR = {"CL1": "energy", "CO1": "energy", "NG1": "energy",
               "GC1": "metals", "SI1": "metals", "HG1": "metals", "PL1": "metals",
               "ZW1": "grains", "ZC1": "grains"}


def _factor_key(ins):
    if ins.kind == "eq":
        return "eq:" + ins.sector
    if ins.kind == "fx":
        return "fx:USD"
    if ins.kind == "crypto":
        return "crypto"
    if ins.kind == "cmd":
        return "cmd:" + _CMD_SECTOR.get(ins.symbol.split()[0], "other")
    return "rates"


def tick():
    """Advance the whole market one second.

    In LIVE_ONLY mode the engine does nothing at all: prices and timestamps
    hold at their last real print until the next provider poll confirms a
    change — 'AS OF' times are always honest.
    """
    if LIVE_ONLY:
        return
    now = time.time()
    burst = _burst() * _session_mult()
    with _lock:
        fm = random.gauss(0, 1)
        fsec = {}
        for ins in UNIVERSE.values():
            kind = ins.kind
            if kind == "bond":                 # derived instruments have no state
                continue
            wm = _MARKET_W.get(kind, 0.2)
            ws = _SECTOR_W.get(kind, 0.0)
            s_i = ins.vol / math.sqrt(252 * 6.5 * 3600) * 1.25 * burst
            if ws:
                key = _factor_key(ins)
                sh = fsec.get(key)
                if sh is None:
                    sh = fsec[key] = random.gauss(0, 1)
            else:
                sh = 0.0
            w_i = math.sqrt(max(1.0 - wm * wm - ws * ws, 0.05))
            r = s_i * (wm * fm + ws * sh + w_i * random.gauss(0, 1))
            px = ins.px * math.exp(r)
            if kind == "rate":                     # yields mean-revert mildly
                px += (ins.base - px) * 0.002
            ins.px = round(px, ins.dec)
            if ins.px > ins.high:
                ins.high = ins.px
            if ins.px < ins.low:
                ins.low = ins.px
            if ins.avg_vol:
                ins.volume += max(1, int(ins.avg_vol / 390 / 60 * random.uniform(0.2, 2.4)))
            ins.vwap = round((ins.vwap * 0.9995) + (ins.px * 0.0005), ins.dec)
            ins.ts = now


def quote(sym, with_desc=False):
    ins = UNIVERSE.get(sym)
    if not ins:
        return None
    if ins.kind == "bond":                     # derived: priced off the curve
        import bonds
        q = bonds.bond_quote(sym, with_desc)
        if LIVE_ONLY and q and q.get("source") not in ("live", "calc"):
            return None                        # curve leg not real → no invented price
        return q
    yh, yl = yearly_range(sym)                 # cache-only: no fetch under _lock
    with _lock:
        if LIVE_ONLY and ins.source not in ("live", "calc"):
            return None                        # strict mode: no real feed → no quote
        chg = ins.px - ins.prev_close
        cap = ins.lcap or (ins.px * ins.shares if ins.shares else 0)
        spread = max(10 ** (-ins.dec) * 2, ins.px * (0.0004 if ins.kind != "fx" else 0.00012))
        pe = ins.lpe if ins.lpe else None      # live-only: heuristics are not real data
        if LIVE_ONLY:
            dy = round(ins.ldiv / ins.px * 100, 2) if (ins.ldiv and ins.px) else None
        else:
            dy = (round(ins.ldiv / ins.px * 100, 2) if ins.ldiv and ins.px
                  else (round(ins.eps * 0.45 / ins.px * 100, 2) if ins.eps and ins.eps > 0 else None))
        q = {
            "symbol": ins.symbol, "name": ins.name, "kind": ins.kind,
            "sector": ins.sector, "exch": ins.exch, "ccy": ins.ccy, "dec": ins.dec,
            "unit": ins.unit, "region": ins.region,
            "px": ins.px, "chg": round(chg, ins.dec + 2), "pct": round(chg / ins.prev_close * 100, 3) if ins.prev_close else 0,
            "open": ins.open, "high": ins.high, "low": ins.low,
            "prev_close": ins.prev_close, "volume": ins.volume, "vwap": ins.vwap,
            "yhigh": yh, "ylow": yl,
            "ext": getattr(ins, "ext", None),
            "bid": round(ins.px - spread / 2, ins.dec), "ask": round(ins.px + spread / 2, ins.dec),
            "bs": (0 if LIVE_ONLY else random.randint(1, 40) * 100) if ins.kind == "eq" else (0 if LIVE_ONLY else random.randint(1, 9) * 1_000_000),
            "as_": (0 if LIVE_ONLY else random.randint(1, 40) * 100) if ins.kind == "eq" else (0 if LIVE_ONLY else random.randint(1, 9) * 1_000_000),
            "cap": round(cap), "shares": ins.shares,
            "eps": (None if LIVE_ONLY else ins.eps),
            "pe": pe,
            "dy": dy,
            "source": ins.source, "ts": int(ins.ts),
        }
        if with_desc:
            q["desc"] = ins.blurb or (f"{ins.name} is listed on {ins.exch} and quoted in {ins.ccy}.")
        return q


_1y_series = {}        # sym -> (ts, daily bars) — long cache keeps Yahoo usage low


def _series_for(sym, allow_fetch=False):
    """1-year series. Cache-only by default so quote() never stalls on a
    network fetch; allow_fetch=True is for background refresh paths."""
    hit = _1y_series.get(sym)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    if not allow_fetch:
        return None
    ins = UNIVERSE.get(sym)
    if not ins or DATA_MODE == "sim":
        return None
    bars = None
    try:
        import live as _live
        got = _live.history(sym, "1Y")
        if got:
            bars = got[0]
    except Exception:
        bars = None
    if not bars and ins.yf and DATA_MODE != "sim":
        try:
            bars = yf_fetch(ins.yf, "1y", "1d")
        except Exception:
            bars = None
    if bars:
        _1y_series[sym] = (time.time(), bars)
    return bars


def refresh_yearly(sym):
    """Background refresh of the 1-year series (network allowed here)."""
    ins = UNIVERSE.get(sym)
    if not ins or DATA_MODE == "sim":
        return
    bars = None
    try:
        import live as _live
        got = _live.history(sym, "1Y")
        if got:
            bars = got[0]
    except Exception:
        bars = None
    if not bars and ins.yf and DATA_MODE != "sim":
        try:
            bars = yf_fetch(ins.yf, "1y", "1d")
        except Exception:
            return
    if bars:
        _1y_series[sym] = (time.time(), bars)


def yearly_range(sym, allow_fetch=False):
    ins = UNIVERSE[sym]
    key = ("1yrange", sym)
    now = time.time()
    hit = _hist_cache.get(key)
    if hit and now - hit[0] < 300:
        return hit[1]
    bars = _series_for(sym, allow_fetch)
    if not bars:
        # no real series → no invented 52-week range
        out = (None, None)
        _hist_cache[key] = (now, out)
        return out
    if len(bars) > 20:
        his = [b[2] for b in bars[-252:]]
        los = [b[3] for b in bars[-252:]]
        out = (max(his), min(los))
    else:
        out = (None, None)
    _hist_cache[key] = (now, out)
    return out


def history(sym, rng="1Y"):
    """Bars for a chart range. Real live history first (live.py), then Yahoo,
    then deterministic sim anchored to the current (live) price."""
    ins = UNIVERSE.get(sym)
    if not ins:
        return None
    if DATA_MODE != "sim":
        try:
            import live as _live
            got = _live.history(sym, rng)
            if got:
                bars, src = got
                return {"symbol": sym, "range": rng,
                        "interval": "1d" if rng not in ("1D", "5D") else rng,
                        "bars": bars, "source": src}
        except Exception:
            pass
        yrange, interval = RANGE_MAP.get(rng, ("1y", "1d"))
        if ins.yf:
            try:
                bars = yf_fetch(ins.yf, yrange, interval)
                return {"symbol": sym, "range": rng, "interval": interval,
                        "bars": bars[-1000:], "source": "live-yf"}
            except Exception:
                pass
    if LIVE_ONLY:
        # strict mode: no simulated prices — an empty result means "no live
        # history available for this range"
        return {"symbol": sym, "range": rng, "interval": "1d", "bars": [], "source": "none"}
    if rng == "1D":
        bars = sim_intraday_bars(sym, minutes=1, sessions=1)
    elif rng == "5D":
        bars = sim_intraday_bars(sym, minutes=15, sessions=5)
    elif rng == "1M":
        bars = sim_daily_bars(sym, 22)
    elif rng == "3M":
        bars = sim_daily_bars(sym, 64)
    elif rng == "6M":
        bars = sim_daily_bars(sym, 128)
    elif rng == "1Y":
        bars = sim_daily_bars(sym, 252)
    elif rng == "2Y":
        bars = sim_daily_bars(sym, 504)
    else:  # 5Y weekly
        d = sim_daily_bars(sym, 1300)
        bars = [d[i] for i in range(0, 1300, 5)][-260:]
    return {"symbol": sym, "range": rng, "interval": "1d" if "D" in rng and rng != "1D" else rng,
            "bars": bars, "source": "sim"}


def _usd_leg(code):
    """Best symbol for pricing 1 unit of `code` against USD: the direct USD
    pair when the universe lists one — _BY_CODE entries are last-wins, so they
    can point at a non-USD cross (EUR -> EURGBP) that _usd_value cannot price.
    None for USD itself."""
    if code == "USD":
        return None
    for cand in (f"{code}USD Curncy", f"USD{code} Curncy"):
        if cand in UNIVERSE:
            return cand
    return _BY_CODE.get(code)


def ensure_cross(code_a, code_b):
    """Create (or fetch) a synthetic FX cross 'AABB Curncy'."""
    sym = f"{code_a}{code_b} Curncy"
    ia = _usd_leg(code_a)
    ib = _usd_leg(code_b)
    # None now means two different things: "leg is USD" (fine — _usd_value
    # returns 1.0) vs "leg code unknown" (fatal). Only the latter rejects.
    if (code_a != "USD" and not ia) or (code_b != "USD" and not ib):
        return None
    with _lock:
        if sym in UNIVERSE:                # check under the lock: no duplicate builds
            return UNIVERSE[sym]
        va = _usd_value(UNIVERSE[ia] if ia else None)
        vb = _usd_value(UNIVERSE[ib] if ib else None)
        if va is None or vb is None:
            return None
        px = va / vb
        dec = 2 if code_b == "JPY" else 4
        cross = _add(sym, f"{code_a}/{code_b} Cross", "fx", "Currency", "FX", code_b,
                     round(px, dec), max(UNIVERSE[ia].vol if ia else 0.0,
                                          UNIVERSE[ib].vol if ib else 0.0) * 0.9, dec,
                     f"{code_a}{code_b}=X")
        cross.source = "sim"
        # if both legs already carry real prices, adopt them immediately
        sa, sb = UNIVERSE[ia].source if ia else "live", UNIVERSE[ib].source if ib else "live"
        if sa in ("live", "calc") and sb in ("live", "calc"):
            r = px / cross.px if cross.px else 1.0
            for f in ("px", "open", "high", "low", "prev_close", "vwap"):
                setattr(cross, f, round(getattr(cross, f) * r, dec))
            cross.source = "calc"
    return cross


def _usd_value(ins):
    """Value of 1 unit of a ccy in USD, for cross building. None for USD itself."""
    if ins is None:
        return 1.0                                            # code_a/b == "USD"
    if ins.symbol.startswith("USD"):
        return 1.0 / ins.px                                   # e.g. USDJPY -> USD per JPY
    if ins.symbol.endswith("USD Curncy"):
        return ins.px                                         # e.g. EURUSD -> USD per EUR
    return None


# ---------------------------------------------------------------------------
# Dynamic symbol discovery: unknown US tickers get added from the live feed
# ---------------------------------------------------------------------------

DISCOVERED = {}          # ticker sym -> name (persisted via prefs)
_FAIL_DISCOVER = {}      # query -> cooldown until (misses are remembered 10 min)
_FAIL_DISCOVER_CAP = 2000


def _remember_discover_miss(q, now):
    """Cooldown a failed discovery, keeping the map bounded (queries are
    client-supplied, so an attacker must not be able to grow it forever)."""
    if len(_FAIL_DISCOVER) >= _FAIL_DISCOVER_CAP:
        for k in [k for k, exp in _FAIL_DISCOVER.items() if exp <= now]:
            _FAIL_DISCOVER.pop(k, None)
        while len(_FAIL_DISCOVER) >= _FAIL_DISCOVER_CAP:
            _FAIL_DISCOVER.pop(next(iter(_FAIL_DISCOVER)))
    _FAIL_DISCOVER[q] = now + 600


def restore_discovered(stored):
    """Re-create runtime-discovered instruments after a server restart.

    They must ALSO re-register in the live quote map — otherwise they exist
    but are never polled, and live-only mode correctly refuses to quote them."""
    import live as livewire
    for sym, entry in (stored or {}).items():
        t = sym.split(" ")[0] if isinstance(sym, str) else ""
        # share-class suffixes are legal discoveries (BRK-B, BRK.B) — the
        # old [A-Z]{1,6} check silently dropped them on every restart
        if not re.fullmatch(r"[A-Z]{1,5}(?:[.-][A-Z])?", t) or sym in UNIVERSE:
            continue
        if isinstance(entry, dict):
            name = entry.get("name") or t
            try:
                px = float(entry.get("px") or 1.0)
            except (TypeError, ValueError):
                continue          # persisted prefs are client-shaped: never let
                                  # one bad entry crash startup for good
            if not math.isfinite(px) or px <= 0:
                continue
        else:
            name, px = (entry or t), 1.0
        E(sym, name, "Equity", "CNBC", px, 0.45, 500_000, 0, 0, 2, t,
          "Discovered symbol via live feed.")
        DISCOVERED[sym] = name
        livewire.CNBC_MAP[sym] = t          # re-register for the live poll
    return len(DISCOVERED)


def discover(query):
    """Try to add an unknown single-token US ticker using CNBC's quote feed.

    Only in live/auto mode; misses are rate-limited for 10 minutes and the
    successfully discovered set persists across restarts."""
    q = (query or "").strip().upper()
    if DATA_MODE == "sim" or not re.fullmatch(r"[A-Z]{1,5}(?:[.-][A-Z])?", q or ""):
        return None
    now = time.time()
    if _FAIL_DISCOVER.get(q, 0) > now:
        return None
    import live as livewire
    import prefs as prefstore
    d = None
    feed_sym = q
    for v in (q, q.replace("-", "."), q.replace(".", "-")):   # BRK-B vs BRK.B styles
        if d:
            break
        try:
            d = (livewire.fetch_cnbc([v]) or {}).get(v)
            if d:
                feed_sym = v          # record the variant that actually answered
        except Exception:
            d = None
    if not d or not d.get("last"):
        _remember_discover_miss(q, now)
        return None
    name = (d.get("name") or q).strip()
    # sanity: the feed fuzzy-matches unrelated instruments (querying NOVOB once
    # returned a Thai bank) — accept only US listings (OTC ADRs included) or a
    # matching name prefix
    exch = (d.get("exchange") or "").upper()
    us_listing = any(x in exch for x in ("NASDAQ", "NYSE", "ARCA", "AMEX", "CBOE", "OTC")) \
        or d.get("country", "").upper() == "US"
    if not us_listing and q[:2] not in name.upper()[:8]:
        _remember_discover_miss(q, now)
        return None
    sym = f"{q} US Equity"
    with _lock:
        if sym in UNIVERSE:
            return UNIVERSE[sym]
        name = (d.get("name") or q).strip().title()[:64] or q
        ins = E(sym, name, "Equity", "CNBC", d["last"], 0.45,
                max(int(d.get("vol") or 0), 500_000), 0, 0, 2, q,
                "Discovered symbol — added from the live feed.")
        # adopt the live session picture immediately
        ins.px = round(d["last"], 2)
        if d.get("prev"):
            ins.prev_close = round(d["prev"], 2)
        if d.get("open"):
            ins.open = round(d["open"], 2)
        if d.get("high"):
            ins.high = max(round(d["high"], 2), ins.px)
        if d.get("low"):
            ins.low = min(round(d["low"], 2), ins.px)
        if d.get("vol"):
            ins.volume = int(d["vol"])
        ins.source = "live"
        ins.ts = now
        DISCOVERED[sym] = name
        livewire.CNBC_MAP[sym] = feed_sym     # keep it live on every poll
        prefstore.set("discovered",
                      {k: {"name": v, "px": UNIVERSE[k].px} for k, v in DISCOVERED.items()})
        return ins


def _tickerish(t):
    """Looks like a US share-class ticker: AAPL, BRK-B, BRK.B, LEN.B..."""
    return bool(re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,9}", (t or "").strip().upper()))


def has_live_feed(sym):
    """True when this ticker has a real data source (quote feed, live curve
    legs, or runtime discovery). Used to filter resolution in live-only mode."""
    ins = UNIVERSE.get(sym)
    if not ins:
        return False
    if ins.kind == "bond" or sym in DISCOVERED or sym in _cnbc_map():
        return True
    return ins.source in ("live", "calc")


def _cnbc_map():
    import live as livewire
    return livewire.CNBC_MAP


def resolve(query, limit=8):
    """Match a user query to universe symbols. Ordered by match quality."""
    q = query.strip().upper()
    if not q:
        return []
    tokens = q.split()
    scored = []
    with _lock:
        for sym, ins in UNIVERSE.items():
            t0 = sym.split()[0]
            score = None
            if sym.upper() == q:                 # case-tolerant exact match wins
                score = 0
            elif t0 == tokens[0]:
                score = 1
            elif t0.startswith(tokens[0]):
                score = 3
            elif ins.name.upper().startswith(tokens[0]):
                score = 4
            elif tokens[0] in ins.name.upper():
                score = 5
            if score is not None:
                scored.append((score, sym, ins))
        scored.sort(key=lambda x: (x[0], len(x[1])))
        out = [{"symbol": s, "name": i.name, "kind": i.kind, "exch": i.exch}
               for _, s, i in scored[:limit]]
    if LIVE_ONLY and out:
        # strict mode: only tickers with a real data source resolve
        out = [o for o in out if has_live_feed(o["symbol"])]
    # synthetic FX cross support: "AUDJPY" or "AUDJPY Curncy"
    if (not out and tokens[0].isalpha() and len(tokens[0]) == 6):
        cross = ensure_cross(tokens[0][:3], tokens[0][3:])
        if cross:
            out = [{"symbol": cross.symbol, "name": cross.name, "kind": "fx", "exch": "FX"}]
    # last resort: discover an unknown US ticker from the live feed.
    # Strip trailing Bloomberg-style suffixes first ("NOKBF US Equity" →
    # NOKBF) — discovery and the SEC master want the bare ticker; the styled
    # form must resolve exactly like the bare one.
    core = list(tokens)
    while len(core) > 1 and core[-1] in ("EQUITY", "INDEX", "CURNCY", "CMDTY",
                                         "GOVT", "CORP", "MUNI", "US"):
        core.pop()
    if not out and len(core) == 1 and _tickerish(core[0]):
        ins = discover(core[0])
        if ins:
            out = [{"symbol": ins.symbol, "name": ins.name, "kind": ins.kind, "exch": ins.exch}]
    # SEC company master: resolve ANY US-listed stock by ticker or company name
    if DATA_MODE != "sim" and not out and (_tickerish(core[0]) or core[0].isalpha()):
        try:
            import live as livewire
            cands = livewire.sec_name_matches(" ".join(core), 6)
            exact = next((c for c in cands if c["ticker"] == core[0]), None)
            if exact:
                ins = discover(tokens[0])      # adopt via live feed, becomes permanent
                if ins:
                    out = [{"symbol": ins.symbol, "name": ins.name, "kind": ins.kind, "exch": ins.exch}]
            if not out:
                for c in cands[:6]:
                    out.append({"symbol": c["ticker"], "name": c["title"], "kind": "eq",
                                "exch": "SEC LIST", "ephemeral": True})   # GO adopts it
        except Exception:
            pass                               # SEC is a bonus source — never fail resolve
    return out


def status():
    with _lock:
        live = sum(1 for i in UNIVERSE.values() if i.source in ("live", "calc"))
        return {"instruments": len(UNIVERSE), "live": live,
                "sim": len(UNIVERSE) - live, "mode": DATA_MODE}

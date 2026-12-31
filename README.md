# Bloomberg Terminal Clone

An educational, self-contained recreation of the Bloomberg Terminal experience — the amber-on-black
command-driven market monitor — running entirely on your machine as a single
Rust binary with the web client built in.

> Educational project. Not affiliated with, endorsed by, or connected to Bloomberg L.P.
> Every price comes from a free public feed. Nothing is simulated.

![look](https://img.shields.io/badge/rust-stable-ff9f1a)

---

## Quick start

```sh
./run.sh            # needs Rust (https://rustup.rs); the first build takes about a minute
```

Then open **http://localhost:8337** — press any key to skip the boot sequence.

```sh
PORT=9000 ./run.sh              # different port
./run.sh --open                 # also open the browser
SEC_USER_AGENT="Your Name you@example.com" ./run.sh   # recommended — SEC rejects/limits requests without a real contact
```

> **Real data only.** Every price on screen comes from a real feed (CNBC / Nasdaq /
> Coinbase / Frankfurter / Treasury.gov) and holds at its last real print between polls.
> Instruments no feed covers (a few commodities, preferreds) show no quote at all.

> **Scan pace.** Nasdaq refuses bulk downloads that come too fast, so the first `ALPHA`/`QULL`
> scan runs at about two stocks a second (roughly 35 minutes for NASDAQ), and pauses and resumes by
> itself if Nasdaq says to slow down. After that, charts stay saved and each new day is added from
> batched quotes (100 stocks a request) by the 17:30 New York scan. Only new listings, splits and
> stocks that missed a day are downloaded again, so leave the app running on weekday evenings.

## What you get

- **Boot sequence** — amber-on-black login screen, `<GO>` to continue
- **Command line** with autocomplete (functions + securities), history (↑/↓), `Tab` to complete,
  and Bloomberg-style security syntax: `AAPL US Equity`, `SPX Index`, `EURUSD Curncy`, `GC1 Comdty`
- **Function-key strip** (F1 HELP … F12 CLIENT) that sets the market-sector context
- **1–4 panel workspace** — commands open in the active (amber-outlined) panel; click any panel to focus
- **Live ticker tape** at the bottom (click a symbol to load it) and world clocks (NY/LDN/ZRH/TYO)
- **Flashing green/red quotes** driven by a 1-second Server-Sent-Events feed
- **Real news wire** from live RSS feeds (CNBC, Google News)

## Functions

| Code  | Screen                                             | Try                                          |
|-------|----------------------------------------------------|----------------------------------------------|
| `WEI` | World equity indices by region + rates/FX strip    | `WEI`                                        |
| `DES` | Security description, key stats, sparkline         | `NVDA` or `AAPL US Equity DES`               |
| `GP`  | Price chart — candles/line, MAs, Bollinger, RSI, MACD, CSV export | `GP TSLA US Equity`, `SPX Index GP` |
| `GIP` | Intraday chart                                     | `GIP SPX Index`                              |
| `QR`  | Quote recap + order-book ladder + trade prints     | `QR EURUSD Curncy`                           |
| `TOP` | Top news wire with category filters + articles     | `TOP`                                        |
| `N`   | Company news for a security                        | `N AAPL US Equity`                           |
| `NSE` | Search the news wire (headline + body)             | `NSE CPI`                                    |
| `MOST`| Most active equities by volume                     | `MOST`                                       |
| `FXC` | FX cross-rate matrix (cells open charts)           | `FXC`                                        |
| `EQS` | Equity screener — sortable, sector filter, CSV     | `EQS`                                        |
| `ALPHA` | Model desk — multi-factor ranking (12-1 momentum, trend, low-vol, value, 52W) of every NASDAQ-listed stock (~4,000) or all US listings; factors gated on full history windows, low-vol inverted, per-component value ranks; sortable/filterable table with raw-value tooltips, rank-change arrows vs the previous scan, in-sample momentum-quintile strip, full CSV; finished ranking persists across server restarts. Research tool, not advice | `ALPHA` |
| `QULL` | Qullamaggie scanner — trend-template gate + momentum burst / breakout / flat-top / pullback / high-tight-flag setups across the same full-market scan (shares ALPHA's engine and bar cache); setup chips, ATR/liquidity metrics, CSV. Criteria approximated from his public streams; not affiliated, not advice | `QULL` |
| `JOBS` | Jobs market dashboard — payrolls (MoM + 3M avg), unemployment, initial/continuing claims with 4-wk avg, JOLTS openings/hires/quits, participation, wages, Sahm rule — official FRED series | `JOBS` |
| `IMAP`| Market-cap treemap heatmap, live-colored           | `IMAP`                                       |
| `SECT`| Sector board — any sector or asset class, live     | `SECT COMMODITY`, `SECT Preferred Stock`, `SECT ETF` |
| `COR` | Correlation matrix + beta vs SPX (1M–1Y)           | `COR AAPL MSFT NVDA`                         |
| `OMON`| Option monitor — Black-Scholes chain, greeks, smile| `OMON AAPL US Equity`                        |
| `ECO` | Economic calendar and latest prints — FRED and FOMC data | `ECO`                              |
| `GC`  | US Treasury yield curve — animated history         | `GC`                                         |
| `BOND`| Bond market — treasuries, corporates, munis        | `BOND GOVT` (F2/F3/F6)                       |
| `YAS` | Yield & spread — duration, DV01, convexity, cashflows | `YAS T 4.0 08/34 Govt`                    |
| `MMKT`| Money markets — SOFR/repo/CP, policy gap (F5)      | `MMKT`                                       |
| `MTGE`| MBS coupon ladder — negative convexity, CPR (F4)   | `MTGE`                                       |
| `WIRP`| Central-bank meeting odds off the front curve      | `WIRP`                                       |
| `EE`  | Earnings estimates & surprise history              | `EE AAPL US Equity`                          |
| `FA`  | Financial analysis — annual statements             | `FA MSFT US Equity`                          |
| `G2`  | Comparative chart — two securities rebased to 100  | `G2 AAPL MSFT`                               |
| `MAP` | World markets bubble map                           | `MAP`                                        |
| `RV`  | Relative value — sector peers, 1M performance      | `RV MSFT US Equity`                          |
| `ALERT`| Price alerts — server-side, toast on trigger      | `ALERT AAPL > 350`, `ALERT CLEAR`            |
| `W`   | Watchlist (persisted locally + on server)          | `W`, `W ADD NFLX US Equity`, `W REMOVE …`    |
| `PORT`| Portfolio with P&L, VaR & 3M analytics vs SPX      | `PORT`, `PORT ADD AAPL 100 250.50`           |
| `STATS`| Server statistics — ticks, polls, caches          | `STATS`                                      |
| `HELP`| Function directory                                 | `HELP` or F1                                 |

Extras: type any printable key to jump to the command line, `Enter` is `<GO>` from anywhere,
unmapped FX crosses like `CADJPY` are synthesized on the fly, panels can be 🔗 linked so
activating a security syncs every linked function, double-click a panel header to maximize it,
workspaces save/recall to nine slots (`SCEN 3` / `RCL 3`), the status bar shows the live NYSE
session, alerts chime, most tables export CSV and charts
export CSV **and PNG**, GP gained LOG scale plus Stochastic/ATR/VWAP studies, and phosphor
themes P1/P3/P4 (green/amber/white) sit next to the clocks. Under ~900px wide the panels
stack vertically for tablet use.

## Data — real by default

Quotes are **real** from free public endpoints (no API keys), polled every ~25 s:

| Source | Covers |
|---|---|
| **CNBC quote API** | batched live quotes: US stocks, 20+ global indices, FX (majors + crosses), WTI/Brent/gas/gold/silver/copper/platinum front-month futures, US Treasury yields (3M–30Y), BTC/ETH |
| **Nasdaq chart API** | real daily OHLCV history for US-listed stocks (GP charts) |
| **Coinbase Exchange** | real daily candles for BTC/ETH |
| **Frankfurter (ECB)** | real daily FX history |
| **Treasury.gov** | official daily yield-curve CSV (real rates history) |
| **Yahoo Finance** | opportunistic extra anchor (often rate-limited; terminal doesn't depend on it) |

Instruments without a real feed show no quote at all, and chart ranges with no real
history show "NO DATA".

Every provider degrades independently: a failure leaves that symbol at its last real
price and backs off.

**Bonds** (`rust/src/bonds.rs`) are derived instruments: each quote re-derives the
yield from its curve leg (plus credit spread) and runs standard semiannual bond
math — clean/dirty price, accrued interest, Macaulay/modified duration, DV01,
convexity — so bond prices tick inversely with the curve every second. F2 GOVT,
F3 CORP and F6 MUNI open the `BOND` market screens; `YAS <bond>` gives the full
yield-and-spread analysis with the cashflow schedule and a ±200bp price/yield
sensitivity chart. Every function key now opens a screen: F4 MTGE, F5 M-MKT,
F7 PFD (preferred-stock board), F8 EQUITY (screener), F9 CMDTY (commodities),
F10 CURNCY (FX matrix), F11 INDEX (index board) — clickable on the strip and
wired to the physical keys too. `SECT <sector>` opens a live board for any
sector or asset class.

## Tests

```sh
./tests/run.sh        # cargo test + node client tests
```

Covers bond and option math, quote handling, no price without a real quote, FX crosses, filing parsers,
alerts, the event stream, request checks, and the scanner and its backtests against stored
answers. No network needed.

The server is in `rust/src/`: `live.rs` (feeds and history), `market.rs` (quotes), `alpha.rs` (scanner), `filings.rs` (SEC and House filings) and
`server.rs` (HTTP and event stream).

## API

| Endpoint | Purpose |
|---|---|
| `GET /api/resolve?q=AAPL` | security lookup |
| `GET /api/quotes?symbols=A,B` | full quotes |
| `GET /api/history?symbol=…&range=1Y` | OHLCV bars (1D…5Y) |
| `GET /api/news?symbol=` | wire items |
| `GET /api/most` | most active equities |
| `GET /api/screen` | whole-universe quote rows (screener) |
| `GET /api/curve` | yield curve — live tenors + official history snapshots |
| `GET /api/bonds?sector=` · `/api/bonds/analysis?symbol=` | bond list + full YAS analytics |
| `GET /api/mtge` | MBS coupon ladder (prepay model) |
| `GET /api/wirp` | central-bank meeting odds off the front curve |
| `GET /api/fund?symbol=` | as-filed SEC fundamentals — annuals, quarters, sector comps |
| `GET /api/stats` | server counters — ticks, requests, poll hits, caches |
| `GET /api/options?symbol=` | Black-Scholes option chain + greeks |
| `GET /api/alerts` · `/add` · `/remove` · `/clear` | price alerts |
| `GET /api/prefs?key=` · `POST /api/prefs` | server-side client state store |
| `GET /api/status` | feed health |
| `GET /api/stream?symbols=A,B` | SSE ticks + fired alerts |

## Notes & limits

- Watchlists and portfolio positions persist in `localStorage` and are mirrored to
  `data/prefs.json` so they survive across browsers; alerts live server-side.
- DES fundamentals (market cap, P/E, dividend yield) come from CNBC where available.
- Options (OMON) are a model: educational Black-Scholes prices with volatility estimated
  from real price history, not market quotes.
- Public endpoints are rate-limited; the terminal paces itself and degrades silently.
- Nothing here is investment advice; it is a UI/engineering homage.

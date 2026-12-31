use crate::alpha::{event_study, Cols, factors, roll_max, session_before, swing, top_up, walk_forward, Ranker};
use crate::filings::*;
use crate::live::{parse_cnbc, parse_fomc, parse_rss, Breaker, Quote};
use crate::market::{Bar, Market};
use crate::server::{disk_file, parse_query, Request};
use crate::util::*;
use crate::{bonds, feeds, hub};
use std::collections::HashMap;

fn quote(last: f64, prev: f64) -> Quote {
    Quote { last, prev: Some(prev), ..Default::default() }
}

#[test]
fn rng_and_rounding_match_cpython() {
    let mut r = PyRandom::new(2026);
    assert_eq!((r.random(), r.randint(1, 100)), include!("../data/rng_2026.in"));
    assert_eq!((rd(2.675, 2), rd(0.5, 0), ri(2.5), ri(3.5)), (2.67, 0.0, 2, 4));
}

#[test]
fn money_keeps_its_sign() {
    for (s, v) in [("-0.74%", -0.74), ("($0.05)", -0.05), ("$-0.05", -0.05), ("-$0.05", -0.05), ("$3,318", 3318.0)] {
        assert_eq!(money(&json!(s)), Some(v), "{s}");
    }
    assert_eq!((money(&json!("N/A")), money(&json!(1.5)), money(&Value::Null)), (None, Some(1.5), None));
}

#[test]
fn nothing_is_shown_without_a_real_quote() {
    let mut m = Market::new();
    assert!(m.quote("AAPL US Equity").is_none());
    assert!(m.quote("T 10Y Govt").is_none());
    assert!(m.ensure_cross("AUD", "JPY").is_none());
    m.apply_quote("AAPL US Equity", &quote(200.0, 198.0));
    let q = m.quote("AAPL US Equity").unwrap();
    assert_eq!((&q["px"], &q["chg"]), (&json!(200.0), &json!(2.0)));
    assert!(["yhigh", "ylow", "pe", "dy"].iter().all(|k| q[*k].is_null()));
}

#[test]
fn quotes_adopt_roll_over_and_keep_extremes() {
    let mut m = Market::new();
    let s = "USGG2YR Index";
    m.apply_quote(s, &quote(4.852, 4.839)); // no open/high/low in the feed
    let i = &m.uni[s];
    assert_eq!((i.open, i.high, i.low), (4.852, 4.852, 4.852));
    let k = "KO US Equity";
    let q = Quote { open: Some(69.5), high: Some(70.5), low: Some(69.2), vol: Some(10.0), ..quote(70.0, 69.0) };
    m.apply_quote(k, &q);
    m.apply_quote(k, &Quote { high: Some(72.0), low: Some(68.0), ..q.clone() }); // between polls
    assert_eq!((m.uni[k].high, m.uni[k].low), (72.0, 68.0));
    m.apply_quote(k, &Quote { prev: Some(70.0), high: Some(70.2), low: Some(69.9), ..q }); // a new day
    assert_eq!((m.uni[k].prev_close, m.uni[k].high, m.uni[k].low), (70.0, 70.2, 69.9));
}

#[test]
fn cross_change_comes_from_its_legs() {
    let mut m = Market::new();
    m.apply_quote("AUDUSD Curncy", &quote(0.66, 0.65));
    m.apply_quote("USDJPY Curncy", &quote(150.0, 148.0));
    let s = m.ensure_cross("AUD", "JPY").unwrap();
    let c = &m.uni[&s];
    assert_eq!((c.px, c.prev_close, c.source), (99.0, 96.2, "calc"));
    assert!(m.ensure_cross("AUD", "ZZZ").is_none());
}

#[test]
fn treasuries_show_the_quoted_price() {
    let maturity = add_days(today(), 3600);
    let row = json!({"FormattedQuoteResult": {"FormattedQuote": {"symbol": "US10Y", "last": "5.076%", "previous_day_closing": "5.056%",
        "coupon": "5.00%", "maturity_date": maturity.to_string(), "bond_last_price": "99.4063", "bond_prev_day_closing_price": "99.5625"}}});
    let mut out = HashMap::new();
    parse_cnbc(&row, &["US10Y".into()], &mut out);
    let mut m = Market::new();
    m.apply_quote("T 10Y Govt", &out["US10Y"]);
    let b = m.quote("T 10Y Govt").unwrap();
    let f = |k| gf(&b, k).unwrap();
    assert_eq!((f("px"), f("yld"), f("yld_chg_bp"), f("coupon")), (99.4063, 5.076, 2.0, 5.0));
    assert!(f("chg") < 0.0 && f("mod_dur") > 6.0 && f("mod_dur") < 9.0);
    // the same yield without a price is not a bond quote
    let mut m = Market::new();
    m.apply_quote("T 10Y Govt", &quote(5.076, 5.056));
    assert!(m.quote("T 10Y Govt").is_none());
}

#[test]
fn month_end_coupons_stay_on_month_ends() {
    let days = bonds::schedule(iso("2028-12-31").unwrap(), iso("2026-12-31").unwrap());
    let days: Vec<String> = days.iter().map(|d| d.to_string()).collect();
    assert_eq!(days, ["2027-06-30", "2027-12-31", "2028-06-30", "2028-12-31"]);
}

#[test]
fn bond_math() {
    let t = iso("2026-01-15").unwrap();
    let sched = bonds::schedule(iso("2036-01-15").unwrap(), t);
    let p = bonds::price(0.05, 5.0, &sched, t);
    assert!((p.clean + p.accrued - 100.0).abs() < 0.02 && p.accrued.abs() < 1e-9);
}

#[test]
fn restored_symbols_skip_junk() {
    let mut m = Market::new();
    let bad = json!({"JUNK": 1, "AAAA Index": {"px": 1}, "TOOLONGX US Equity": {}});
    for v in [json!(null), json!([]), json!("x"), bad] {
        assert_eq!(m.restore_discovered(&v), 0);
    }
    assert_eq!(m.restore_discovered(&json!({"BRK-B US Equity": {"name": "Berkshire", "px": 480, "feed": "BRK.B"}})), 1);
    assert_eq!(m.cnbc["BRK-B US Equity"], "BRK.B");
}

#[test]
fn cnbc_rows_and_share_class_alias() {
    let d = json!({"FormattedQuoteResult": {"FormattedQuote": {"symbol": "BRK.B", "last": "480.10", "change": "+1",
        "previous_day_closing": "479.00", "volume": "1,234", "mktcapView": "1.04T", "ExtendedMktQuote": {"last": "$481.00", "change": "+0.9"}}}});
    let mut out = HashMap::new();
    parse_cnbc(&d, &["BRK-B".into()], &mut out);
    let q = &out["BRK-B"];
    assert_eq!((q.last, q.prev, q.vol, q.cap), (480.10, Some(479.0), Some(1234.0), Some(1.04e12)));
    assert_eq!(q.ext, Some((481.0, "+0.9".into())));
}

#[test]
fn fomc_page() {
    let row = |m: &str, d: &str, x: &str| {
        format!(r#"<div class="row fomc-meeting" "><div class="fomc-meeting__month"><strong>{m}</strong></div><div class="fomc-meeting__date">{d}</div><p>{x}</p></div>"#)
    };
    let html = ["<h4>2027 FOMC Meetings</h4>".to_string(), row("January", "26-27", ""), row("Apr/May", "30-1*", ""),
        row("October", "26-27", "Monetary Policy Strategy Meeting"), row("August", "22 (notation vote)", "")].concat();
    let got: Vec<String> = parse_fomc(&html).iter().map(|d| d.to_string()).collect();
    assert_eq!(got, ["2027-01-27", "2027-05-01"]);
}

#[test]
fn breaker_opens_after_repeated_stalls() {
    let mut b = Breaker::default();
    (1..Breaker::LIMIT).for_each(|_| b.note(false));
    b.note(true); // one answer resets the count
    (1..Breaker::LIMIT).for_each(|_| b.note(false));
    assert!(!b.is_open());
    b.note(false);
    assert!(b.is_open());
    b.note(true); // a request already in flight got through
    assert!(!b.is_open());
    b.refused(); // rate limited: a reply still in flight does not lift it
    b.note(true);
    assert!(b.is_open());
}

#[test]
fn rss_refuses_entities() {
    let ok = "<rss><channel><title>x</title><item><title>Fed holds, bonds rally</title><source>Reuters Business</source><link>http://a</link><pubDate>Wed, 30 Dec 2026 12:00:00 GMT</pubDate></item></channel></rss>";
    let got = parse_rss(ok, "CNBC", 5).unwrap();
    assert_eq!((got.len(), &got[0]["source"], &got[0]["category"]), (1, &json!("Reuters Busi"), &json!("RATES")));
    assert_eq!(got[0]["ts"], 1798632000);
    assert!(parse_rss("<!DOCTYPE r [<!ENTITY a \"b\">]><r>&a;</r>", "", 5).is_err());
}

#[test]
fn fred_yoy_and_sahm() {
    let obs: feeds::Obs = (1..24).filter(|m| *m != 10)
        .map(|m| (format!("{}-{:02}-01", 2025 + (m - 1) / 12, (m - 1) % 12 + 1), 100.0 + m as f64)).collect();
    assert!((feeds::yoy(&obs).unwrap() - (123.0 / 111.0 - 1.0) * 100.0).abs() < 1e-9);
    assert_eq!(feeds::yoy(&obs[..obs.len() - 1].to_vec()), None); // year-ago month never published
    let u = [vec![4.0; 6], vec![3.7], vec![4.0; 6], vec![4.2; 3]].concat();
    assert_eq!(feeds::sahm(&u), (Some(0.30), false));
    assert_eq!(feeds::parse_fred("observation_date,X\n2026-01-01,4.3\n2026-02-01,.\n").len(), 1);
}

#[test]
fn calendar_session_codes() {
    let r = feeds::calendar_row("earnings", "2027-01-14", &json!({"symbol": "jpm", "time": "time-pre-market", "epsForecast": "($0.05)", "noOfEsts": "n/a"}));
    assert_eq!((&r["time"], &r["eps_est"], &r["n_ests"], &r["symbol"]), (&json!("BMO"), &json!(-0.05), &json!(0), &json!("JPM")));
}

#[test]
fn ptr_text() {
    let text = "SP Amazon.com, Inc. - Common Stock\n(AMZN) [ST]\nS (partial) 12/24/2025 12/24/2025 $1,000,001 -\n$5,000,000\n\
        F\0\0 S\0\0: New\nD\0\0: Sold 20,000 shares.\nSP Apple Inc. - Common Stock (AAPL)\n[ST] S (partial) 12/24/2025 12/24/2025 $5,000,001 -\n$25,000,000\n\
        F S: New\nSP NVIDIA Corporation - Common Stock\n(NVDA) [OP]\nP 07/24/202607/24/2026$1,000,001 - $5,000,000\n\
        SP A Municipal Bond [GS] P 01/16/2026 01/16/2026 $1,001 - $15,000\nDigitally Signed: Hon. X , 01/23/2026\n";
    let t = parse_ptr(text);
    let got: Vec<_> = t.iter().map(|t| (t.ticker.as_deref().unwrap_or(""), t.txtype, t.min, t.max)).collect();
    assert_eq!(got, [("AMZN", "SELL", 1000001, 5000000), ("AAPL", "SELL", 5000001, 25000000), ("NVDA", "BUY", 1000001, 5000000)]);
    assert_eq!((t[0].desc.as_str(), t[0].asset.as_str(), t[0].member.as_str()), ("Sold 20,000 shares.", "Amazon.com, Inc. - Common Stock", "Hon. X"));
}

#[test]
fn exchange_is_not_a_sale() {
    let mut t = parse_ptr("SP Acme Corp (ACME) [ST] P 01/16/2026 01/16/2026 $1 - $3\nSP Acme Corp (ACME) [ST] E 01/16/2026 01/16/2026 $1 - $3\n");
    t.iter_mut().for_each(|t| t.tx_date = today());
    let r = &top_bought(&t, 90)[0];
    assert_eq!((&r["buys"], &r["sells"], &r["buyers"], &r["net"]), (&json!(1), &json!(0), &json!(1), &json!(1)));
}

#[test]
fn form4_iso_dates_and_words() {
    let xml = "<ownershipDocument><issuer><issuerName>ACME</issuerName><issuerTradingSymbol>ACM</issuerTradingSymbol></issuer>\
        <reportingOwner><reportingOwnerId><rptOwnerName>DOE J</rptOwnerName></reportingOwnerId><reportingOwnerRelationship><isDirector>true</isDirector></reportingOwnerRelationship></reportingOwner>\
        <nonDerivativeTable><nonDerivativeTransaction><transactionDate><value>2026-07-24</value></transactionDate><transactionCoding><transactionCode>P</transactionCode></transactionCoding>\
        <transactionAmounts><transactionShares><value>100</value></transactionShares><transactionPricePerShare><value>12.5</value></transactionPricePerShare>\
        <transactionAcquiredDisposedCode><value>A</value></transactionAcquiredDisposedCode></transactionAmounts></nonDerivativeTransaction></nonDerivativeTable></ownershipDocument>";
    let f = parse_form4(xml).unwrap();
    assert_eq!((f.role.as_str(), f.owner.as_str(), f.ticker.as_str()), ("Director", "DOE J", "ACM"));
    assert_eq!(f.buys, [(100.0, Some(12.5), iso("2026-07-24"))]);
    assert!(parse_form4(&xml.replace(">P<", ">S<")).is_none());
}

#[test]
fn holdings_keep_options_apart() {
    let row = |cusip: &str, v: i32, n: i32, pc: &str| format!("<n1:infoTable><n1:nameOfIssuer>{cusip}</n1:nameOfIssuer><n1:titleOfClass>COM</n1:titleOfClass><n1:cusip>{cusip}</n1:cusip><n1:value>{v}</n1:value><n1:shrsOrPrnAmt><n1:sshPrnamt>{n}</n1:sshPrnamt></n1:shrsOrPrnAmt>{pc}</n1:infoTable>");
    let doc = |r: String| parse_infotable(&format!("<n1:informationTable xmlns:n1=\"x\">{r}</n1:informationTable>")).unwrap();
    let new = doc(row("A", 100, 10, "") + &row("A", 900, 90, "<n1:putCall>Put</n1:putCall>") + &row("B", 50, 5, ""));
    assert_eq!((new.len(), new["A"].shares, new["A|PUT"].option), (3, 10.0, true));
    let old = doc(row("A", 80, 20, "") + &row("C", 70, 7, ""));
    let tags: Vec<Value> = diff_positions(&new, &old).iter().map(|r| r["tag"].clone()).collect();
    assert_eq!(tags, ["NEW", "TRIMMED", "EXITED", "NEW"]);
    assert_eq!(norm_name("Taiwan Semiconductor Mfg Co Ltd"), "TAIWAN SEMICONDUCTOR MANUFACTURING");
}

#[test]
fn alerts() {
    let a = json!({"id": 1, "symbol": "X", "op": "%", "px": 5.0, "ref": 100.0});
    assert!(hub::valid_alert(&a) && hub::alert_hit(&a, 94.9) && !hub::alert_hit(&a, 104.0));
    for bad in [json!(7), json!({"id": 2}), json!({"id": 1, "symbol": "X", "op": "%", "px": 5}), json!({"id": 1, "symbol": "X", "op": ">", "px": "5"})] {
        assert!(!hub::valid_alert(&bad), "{bad}");
    }
}

#[test]
fn stream_sends_only_changes() {
    let sym = "MSFT US Equity".to_string();
    crate::market::market().apply_quote(&sym, &quote(500.0, 499.0));
    let (id, rx) = hub::register(&[sym.clone(), "NOPE".into()]);
    hub::push_quotes();
    assert!(rx.try_recv().unwrap().contains("500.0"));
    hub::push_quotes();
    assert!(rx.try_recv().is_err()); // nothing moved
    crate::market::market().apply_quote(&sym, &quote(501.0, 499.0));
    hub::push_quotes();
    assert!(rx.try_recv().unwrap().contains("501.0"));
    hub::unregister(id);
}

fn request(path: &str, headers: &[(&str, &str)]) -> Request {
    let headers = headers.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect();
    let (p, q) = path.split_once('?').unwrap_or((path, ""));
    Request { method: "GET".into(), path: p.into(), query: parse_query(q), headers }
}

#[test]
fn request_checks() {
    let host = ("host", "localhost:8337");
    for h in ["localhost:8337", "127.0.0.1", "[::1]:8337"] {
        assert!(request("/", &[("host", h)]).local_host(), "{h}");
    }
    for h in ["evil.example", "localhost.evil.example", ""] {
        assert!(!request("/", &[("host", h)]).local_host(), "{h}");
    }
    assert!(request("/", &[host]).same_origin() && request("/", &[host, ("origin", "http://localhost:8337")]).same_origin());
    for bad in [("sec-fetch-site", "cross-site"), ("sec-fetch-site", "same-site"), ("origin", "https://evil.example"), ("origin", "null")] {
        assert!(!request("/", &[host, bad]).same_origin(), "{bad:?}");
    }
    assert!(request("/api/alerts/add?x=1", &[]).mutates() && request("/api/qull/backtest?go=1", &[]).mutates());
    assert!(!request("/api/qull/backtest", &[]).mutates() && !request("/api/alerts", &[]).mutates());
    let q = parse_query("a=1+2%20%3E&b=&a=9&c=%zz");
    assert_eq!((q["a"].as_str(), q.get("b"), q["c"].as_str()), ("1 2 >", None, "%zz"));
}

#[test]
fn static_files_stay_inside_web() {
    let web = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../web");
    assert!(disk_file(&web, "index.html").is_ok() && disk_file(&web, "js/main.js").is_ok());
    assert_eq!(disk_file(&web, "../README.md"), Err(403));
    assert_eq!(disk_file(&web, "nope.js"), Err(404));
}

#[test]
fn scanner_pieces() {
    let r = Ranker::new([Some(1.0), None, Some(2.0), Some(2.0), Some(f64::NAN)]);
    assert_eq!((r.pct(Some(1.0)), r.pct(Some(2.0)), r.pct(None)), (0.0, 33.0, 50.0));
    assert_eq!(roll_max(&[3.0, 1.0, 2.0, 5.0, 4.0, 1.0], 2), [3.0, 3.0, 2.0, 5.0, 5.0, 4.0]);
}

fn close(a: &Value, b: &Value, path: &str) {
    match (a, b) {
        (Value::Object(x), Value::Object(y)) => {
            for (k, v) in x {
                close(v, y.get(k).unwrap_or(&Value::Null), &format!("{path}.{k}"));
            }
        }
        (Value::Array(x), Value::Array(y)) => {
            assert_eq!(x.len(), y.len(), "{path}");
            x.iter().zip(y).enumerate().for_each(|(i, (x, y))| close(x, y, &format!("{path}[{i}]")));
        }
        (Value::Number(x), Value::Number(y)) => {
            let (x, y) = (x.as_f64().unwrap(), y.as_f64().unwrap());
            assert!((x - y).abs() <= 1e-9 * x.abs().max(1.0), "{path}: {x} != {y}");
        }
        _ => assert_eq!(a, b, "{path}"),
    }
}

/// Saved charts grow from batched quotes, and refuse whatever does not line up.
#[test]
fn saved_charts_top_up_from_quotes() {
    let bar = |d: &str, c: f64| Bar::day(d, c, c, c, c, 100.0);
    let q = |day: &str, last: f64, prev: f64| Quote {
        day: day.into(), open: Some(last), high: Some(last + 1.0), low: Some(last - 1.0), vol: Some(5e5), ..quote(last, prev)
    };
    let run = |last: Bar, q: &Quote, before: Option<&str>, closed: bool| {
        let mut b = vec![bar("2026-12-23", 9.0), last];
        (top_up(&mut b, q, before, closed), b)
    };
    let (mon, tue) = (Some("2026-12-28"), q("2026-12-29", 11.0, 10.0));
    let (ok, b) = run(bar("2026-12-28", 10.0), &tue, mon, true);
    assert!(ok && b.len() == 3 && b[2] == Bar::day("2026-12-29", 11.0, 12.0, 10.0, 11.0, 5e5));
    let (ok, b) = run(bar("2026-12-28", 10.0), &tue, mon, false);
    assert!(ok && b.len() == 2); // still trading: nothing half-finished is saved
    let (ok, b) = run(bar("2026-12-29", 10.7), &tue, mon, true);
    assert!(ok && b.len() == 2 && b[1].c == 11.0); // a bar saved mid-session is finished
    assert!(run(bar("2026-12-29", 11.0), &tue, None, true).0); // already current
    assert!(!run(bar("2026-12-28", 40.0), &tue, mon, true).0); // split
    assert!(!run(bar("2026-12-24", 10.0), &tue, mon, true).0); // missed a day, same price by chance
    let cleared = Quote { open: Some(0.0), high: Some(0.0), low: Some(0.0), ..tue.clone() };
    assert!(!run(bar("2026-12-28", 10.0), &cleared, mon, true).0); // feed cleared overnight

    let many = |matching: usize| -> Vec<(Vec<Bar>, Quote)> {
        (0..40).map(|i| (vec![bar("2026-12-28", if i < matching { 10.0 } else { 12.0 })], tue.clone())).collect()
    };
    assert_eq!(session_before(&many(38), "2026-12-29").as_deref(), mon);
    assert_eq!(session_before(&many(6), "2026-12-29"), None);
}

/// Factors, setups and both backtests over 60 synthetic names. The expected
/// values came from the independent Python implementation this server replaced.
#[test]
fn scanner_matches_golden_answers() {
    let want: Value = serde_json::from_str(include_str!("../data/scan_golden.json")).unwrap();
    let mut days = vec![];
    let mut d = iso("2024-11-01").unwrap();
    while days.len() < 520 {
        if !weekend(d) {
            days.push(d);
        }
        d = add_days(d, 1);
    }
    let mut r = PyRandom::new(11);
    let series: Vec<Vec<Bar>> = (0..60).map(|_| {
        let (mut px, drift, vol) = (r.uniform(8.0, 300.0), r.uniform(-0.001, 0.004), r.uniform(0.008, 0.05));
        days.iter().map(|d| {
            let o = px;
            px = (px * (1.0 + r.gauss(drift, vol))).max(0.5);
            let h = o.max(px) * (1.0 + r.random() * vol / 2.0);
            let l = o.min(px) * (1.0 - r.random() * vol / 2.0);
            Bar::day(d, o, h, l, px, r.randint(500_000, 9_000_000) as f64)
        }).collect()
    }).collect();
    close(&want["last_bar"], &series[59][519].json(), "last_bar");
    let fs: Vec<Value> = series[..8].iter().map(|b| {
        let f = factors(b, Some(20.0), Some(1.0)).unwrap();
        json!([f.mom, f.trd, f.vol, f.vlq, f.hi, f.fwd, f.adv_usd])
    }).collect();
    close(&want["factors"], &json!(fs), "factors");
    let tags: Vec<Value> = series.iter().map(|b| json!(swing(b, None).unwrap().shapes)).collect();
    close(&want["setups"], &json!(tags), "setups");
    close(&want["walk"], &walk_forward(&series), "walk");
    // the old rules live on in the study under their own names
    let got = event_study(&series, &[]);
    for (was, is) in [("BREAKOUT", "OLD BREAKOUT"), ("FLAT TOP", "OLD FLAT TOP"), ("BURST", "BURST"), ("PULLBACK", "PULLBACK"), ("HTF", "HTF")] {
        close(&want["events"]["setups"][was], &got["setups"][is], is);
    }
}

/// Pump and dumps: a one-day double, or a run out of nowhere.
#[test]
fn pumps_are_spotted() {
    let why = |c: &[f64], v: &[f64]| Cols { o: c, h: c, l: c, c, v }.pump(c.len() - 1);
    let (flat, busy) = (vec![20.0; 150], vec![1e6; 150]);
    assert_eq!(why(&flat, &busy), None);
    let jump = |day: usize, to: f64| (0..150).map(|i| if i < day { 20.0 } else { to }).collect::<Vec<f64>>();
    assert_eq!(why(&jump(140, 41.0), &busy), Some("DOUBLED IN A DAY"));
    assert_eq!(why(&jump(140, 32.0), &busy), None); // +60% can be a real earnings gap
    assert_eq!(why(&jump(80, 41.0), &busy), None); // more than three months ago
    let woke: Vec<f64> = (0..150).map(|i| if i < 135 { 2e4 } else { 9e6 }).collect();
    assert_eq!(why(&flat, &woke), Some("BARELY TRADED BEFORE"));
    assert_eq!(why(&flat[..60], &busy[..60]), None); // a new listing that trades
}

/// A penny stock that later reverse-split must not pass as a $60 stock.
#[test]
fn study_prices_undo_later_splits() {
    let mut day = iso("2025-01-01").unwrap();
    let bars: Vec<Bar> = (0..200).map(|i| {
        day = add_days(day, 1);
        let c = if i % 60 == 59 { 90.0 } else { 60.0 };
        Bar::day(day, if i % 60 == 59 { 72.0 } else { c }, c, c, c, if i % 60 == 59 { 9e6 } else { 1e6 })
    }).collect();
    let hits = |splits: &[Vec<(String, f64)>]| gf(&event_study(&[bars.clone()], splits)["setups"]["EP"], "n").unwrap_or(0.0);
    assert!(hits(&[]) > 0.0);
    assert_eq!(hits(&[vec![("2026-06-01".into(), 0.01)]]), 0.0); // 1-for-100 later: really 60 cents
    assert!(hits(&[vec![("2024-06-01".into(), 0.01)]]) > 0.0); // before the chart begins: no effect
}

/// His three setups, each on a chart drawn to match and on ones that do not.
#[test]
fn his_setups_match_their_descriptions() {
    // flat, then +60% in 3 weeks, then `days` of tightening with rising lows
    let draw = |days: usize| {
        let mut c: Vec<f64> = vec![10.0; 80];
        (1..=15).for_each(|i| c.push(10.0 + 0.4 * i as f64));
        (0..days).for_each(|i| c.push(15.0 + 0.8 * i as f64 / days as f64));
        let w: Vec<f64> = (0..c.len()).map(|i| if i < 95 { 0.02 } else { 0.03 - 0.02 * (i - 95) as f64 / days as f64 }).collect();
        let h: Vec<f64> = c.iter().zip(&w).map(|(c, w)| c * (1.0 + w)).collect();
        let l: Vec<f64> = c.iter().zip(&w).map(|(c, w)| c * (1.0 - w)).collect();
        (c.clone(), h, l, c, vec![1e6; 95 + days])
    };
    type Chart = (Vec<f64>, Vec<f64>, Vec<f64>, Vec<f64>, Vec<f64>);
    fn cols(x: &Chart) -> (Cols<'_>, usize) {
        (Cols { o: &x.0, h: &x.1, l: &x.2, c: &x.3, v: &x.4 }, x.3.len() - 1)
    }
    let add = |x: &Chart, o: f64, h: f64, l: f64, c: f64, v: f64| {
        let mut y = x.clone();
        (y.0.push(o), y.1.push(h), y.2.push(l), y.3.push(c), y.4.push(v));
        y
    };
    let base = |x: &Chart| { let (k, t) = cols(x); k.base(t) };
    let flat = draw(20);
    assert_eq!(base(&flat), Some("FLAT TOP"));
    assert_eq!(base(&add(&flat, 15.9, 17.5, 15.8, 17.3, 3e6)), Some("BREAKOUT"));
    assert_eq!(base(&draw(6)), None); // under two weeks
    assert_eq!(base(&add(&flat, 15.0, 15.0, 12.0, 12.2, 3e6)), None); // broke down
    let mut quiet = flat.clone();
    quiet.2.iter_mut().take(95).for_each(|l| *l = 14.0); // no big move before it
    assert_eq!(base(&quiet), None);

    let still: Chart = { let c = vec![20.0; 150]; (c.clone(), c.clone(), c.clone(), c, vec![1e6; 150]) };
    let ep = |x: &Chart| { let (k, t) = cols(x); k.ep(t) };
    let hit = ep(&add(&still, 23.0, 25.0, 22.8, 24.5, 6e6)).unwrap();
    assert!((hit.gap - 0.15).abs() < 1e-9 && hit.volx == 6.0 && hit.flat);
    assert_eq!(ep(&add(&still, 21.0, 25.0, 20.8, 24.5, 6e6)), None); // 5% gap
    assert_eq!(ep(&add(&still, 23.0, 25.0, 22.8, 24.5, 2e6)), None); // ordinary volume
    assert_eq!(ep(&add(&still, 23.0, 23.5, 20.1, 20.5, 6e6)), None); // sold off

    let mut up = still.clone();
    for c in [24.0, 28.0, 32.0] {
        up = add(&up, c, c, c, c, 5e6);
    }
    let (k, t) = cols(&up);
    assert!(k.para_short(t, 1e9) && !k.para_short(t, 5e7)); // +60%: enough for a big name only
    let red = add(&up, 31.0, 31.0, 31.0, 31.0, 5e6);
    let (k, t) = cols(&red);
    assert!(!k.para_short(t, 1e9)); // the streak is over
}

/// Raw bytes in, whole response out, over a real socket.
fn talk(port: u16, raw: &[u8]) -> String {
    use std::io::{Read, Write};
    let mut s = std::net::TcpStream::connect(("127.0.0.1", port)).unwrap();
    s.set_read_timeout(Some(std::time::Duration::from_secs(10))).unwrap();
    let _ = s.write_all(raw); // the server may refuse and close mid-write
    let _ = s.shutdown(std::net::Shutdown::Write);
    let mut out = Vec::new();
    let _ = s.read_to_end(&mut out);
    String::from_utf8_lossy(&out).into_owned()
}

#[test]
fn http_server_survives_hostile_traffic() {
    let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let port = l.local_addr().unwrap().port();
    std::thread::spawn(move || crate::server::serve(l, true));
    let get = |p: &str, extra: &str| talk(port, format!("GET {p} HTTP/1.1\r\nHost: localhost\r\n{extra}\r\n").as_bytes());
    let post = |body: &str, extra: &str| {
        talk(port, format!("POST /api/prefs HTTP/1.1\r\nHost: localhost\r\nContent-Length: {}\r\n{extra}\r\n{body}", body.len()).as_bytes())
    };
    let is = |r: String, code: &str| assert!(r.starts_with(&format!("HTTP/1.1 {code}")), "want {code}, got {}", head(&r, 200));
    is(get("/", ""), "200");
    is(get("/../Cargo.toml", ""), "404");
    is(get("/%2e%2e/%2e%2e/etc/passwd", ""), "404");
    is(get("/api/nope", ""), "404");
    is(get("/api/quotes?symbols=%ff%00,,,%F0%9F%98%80%20Curncy,AAAAAA%20Curncy", ""), "200");
    is(get("/api/history?symbol=&range=%00", ""), "404");
    is(get("/api/alerts/add?symbol=AAPL%20US%20Equity&op=%3E&px=NaN", ""), "400");
    is(get("/api/alerts/clear", "Sec-Fetch-Site: cross-site\r\n"), "403");
    is(talk(port, b"GET / HTTP/1.1\r\nHost: evil.example\r\n\r\n"), "403");
    is(talk(port, b"DELETE / HTTP/1.1\r\nHost: localhost\r\n\r\n"), "501");
    for bad in ["", "[]", "{", "{\"key\":1}", "{\"key\":\"\"}"] {
        is(post(bad, ""), "400");
    }
    is(post("{\"key\":\"t\",\"value\":[1]}", ""), "200");
    is(post("{\"key\":\"t\"}", "Origin: https://evil.example\r\n"), "403");
    is(talk(port, b"POST /api/prefs HTTP/1.1\r\nHost: localhost\r\nContent-Length: 99999999\r\n\r\n"), "413");
    is(talk(port, b"POST /api/prefs HTTP/1.1\r\nHost: localhost\r\nContent-Length: -5\r\n\r\n"), "400");
    is(talk(port, b"POST /api/prefs HTTP/1.1\r\nHost: localhost\r\nContent-Length: 50\r\n\r\nshort"), "408");
    // garbage, a cut-off request and an endless header must only cost their own connection
    talk(port, &[0xff; 3000]);
    talk(port, b"GET / HT");
    talk(port, format!("GET / HTTP/1.1\r\nX: {}", "a".repeat(200_000)).as_bytes());
    let all: Vec<usize> = (0..200).collect();
    let ok = par_map(&all, 20, |i| {
        let p = ["/api/status", "/api/screen", "/api/bonds", "/js/main.js", "/api/fomc", "/api/prefs?key=t"][i % 6];
        get(p, "Connection: close\r\n").starts_with("HTTP/1.1 200")
    });
    assert!(ok.iter().all(|x| *x));
}

// --- CPython-compatible random.Random --------------------------------------
// The golden scanner answers were made from Python's generator, so the test data
// has to be drawn from the same one.

struct PyRandom {
    mt: [u32; 624],
    idx: usize,
    gauss_next: Option<f64>,
}

impl PyRandom {
    fn new(seed: u64) -> Self {
        let mut key = vec![seed as u32];
        if seed >> 32 != 0 {
            key.push((seed >> 32) as u32);
        }
        let mut mt = [0u32; 624];
        mt[0] = 19_650_218;
        for i in 1..624 {
            mt[i] = 1_812_433_253u32.wrapping_mul(mt[i - 1] ^ (mt[i - 1] >> 30)).wrapping_add(i as u32);
        }
        let (mut i, mut j) = (1, 0);
        for _ in 0..624 {
            mt[i] = (mt[i] ^ (mt[i - 1] ^ (mt[i - 1] >> 30)).wrapping_mul(1_664_525))
                .wrapping_add(key[j])
                .wrapping_add(j as u32);
            i += 1;
            j = (j + 1) % key.len();
            if i == 624 {
                mt[0] = mt[623];
                i = 1;
            }
        }
        for _ in 0..623 {
            mt[i] = (mt[i] ^ (mt[i - 1] ^ (mt[i - 1] >> 30)).wrapping_mul(1_566_083_941)).wrapping_sub(i as u32);
            i += 1;
            if i == 624 {
                mt[0] = mt[623];
                i = 1;
            }
        }
        mt[0] = 0x8000_0000;
        PyRandom { mt, idx: 624, gauss_next: None }
    }

    fn next(&mut self) -> u32 {
        if self.idx >= 624 {
            for k in 0..624 {
                let y = (self.mt[k] & 0x8000_0000) | (self.mt[(k + 1) % 624] & 0x7fff_ffff);
                self.mt[k] = self.mt[(k + 397) % 624] ^ (y >> 1) ^ ((y & 1).wrapping_neg() & 0x9908_b0df);
            }
            self.idx = 0;
        }
        let mut y = self.mt[self.idx];
        self.idx += 1;
        y ^= y >> 11;
        y ^= (y << 7) & 0x9d2c_5680;
        y ^= (y << 15) & 0xefc6_0000;
        y ^ (y >> 18)
    }

    fn random(&mut self) -> f64 {
        let (a, b) = ((self.next() >> 5) as f64, (self.next() >> 6) as f64);
        (a * 67_108_864.0 + b) / 9_007_199_254_740_992.0
    }

    fn uniform(&mut self, a: f64, b: f64) -> f64 {
        a + (b - a) * self.random()
    }

    fn gauss(&mut self, mu: f64, sigma: f64) -> f64 {
        let z = self.gauss_next.take().unwrap_or_else(|| {
            let x = self.random() * std::f64::consts::TAU;
            let g = (-2.0 * (1.0 - self.random()).ln()).sqrt();
            self.gauss_next = Some(x.sin() * g);
            x.cos() * g
        });
        mu + z * sigma
    }

    fn below(&mut self, n: usize) -> usize {
        let bits = usize::BITS - n.leading_zeros();
        loop {
            let r = (self.next() >> (32 - bits)) as usize;
            if r < n {
                return r;
            }
        }
    }

    fn randint(&mut self, a: i64, b: i64) -> i64 {
        a + self.below((b - a + 1) as usize) as i64
    }
}

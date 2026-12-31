//! Regulatory filings: House stock disclosures (PTR), SEC Form 4 insider buys,
//! 13F fund holdings and XBRL fundamentals. Everything is read from the filing
//! itself; what cannot be parsed is skipped, never guessed.

use crate::live::{sec_master, Master};
use crate::market::market;
use crate::util::*;
use chrono::{Datelike, NaiveDate};
use indexmap::IndexMap;
use regex::Regex;
use roxmltree::{Document, Node};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::sync::{Arc, LazyLock, Mutex};

macro_rules! re {
    ($p:expr) => {{
        static R: LazyLock<Regex> = LazyLock::new(|| Regex::new($p).unwrap());
        &*R
    }};
}

fn name<'a>(n: Node<'a, '_>) -> &'a str {
    n.tag_name().name()
}

// === House PTRs ==================================================================

const HOUSE: &str = "https://disclosures-clerk.house.gov";
const TRACKED: [&str; 22] = [
    "Pelosi", "Greene", "Khanna", "McCaul", "Gottheimer", "Wasserman Schultz", "Beyer", "Moore", "Lee", "Sherman",
    "Suozzi", "Sessions", "Carter", "Pingree", "Mann", "Williams", "Crenshaw", "Jacobs", "Lofgren", "Matsui",
    "Norcross", "Raskin",
];

#[derive(Clone, Debug)]
pub struct Trade {
    pub asset: String,
    pub ticker: Option<String>,
    pub atype: String,
    pub txtype: &'static str,
    pub tx_date: NaiveDate,
    pub notif_date: NaiveDate,
    pub min: i64,
    pub max: i64,
    pub desc: String,
    pub filed: Option<NaiveDate>,
    pub member: String,
    pub filing: Filing,
}

#[derive(Clone, Debug, Default)]
pub struct Filing {
    member: String,
    office: String,
    id: String,
    url: String,
}

#[derive(Default)]
struct Congress {
    updated: Option<String>,
    scanning: bool,
    trades: Vec<Trade>,
}

static CONGRESS: LazyLock<Mutex<Congress>> = LazyLock::new(Default::default);

/// Transactions in one PTR's text: up to three asset lines, a transaction line
/// "P 07/24/2026 07/24/2026 $1,000,001 - $5,000,000", then "D: description".
pub fn parse_ptr(text: &str) -> Vec<Trade> {
    let tx = re!(r"([PSE])\s*(?:\(partial\)\s*)?(\d{2}/\d{2}/\d{4})\s*(\d{2}/\d{2}/\d{4})?\s*>?\s*\$?\s*([\d,]+)(?:\s*-\s*\$?\s*([\d,]+))?");
    let asset = re!(r"^(?:(?:SP|JC|DC|SC|PR|JT|C|F|S)\s+|O\s*[:#]\s+)*(.+?)\s*(?:\(([A-Z]{1,5}(?:\.[A-Z])?)\)\s*)?\[([A-Z]{2})\]\s*$");
    let skip = re!(r"^(?:F\s+S\s*:|:\s*New\b|(?:[A-Z]\s+){0,3}[A-Z]$)");
    const NOISE: [&str; 11] = [
        "ID Owner Asset", "Amount Cap.", "Gains >", "$200?", "* For the complete list", "Clerk of the House",
        "I CERTIFY", "asset-type-codes", "Status:", "State/District", "Filing ID",
    ];
    let text = text.replace('\0', " "); // PDF extraction leaves NULs for gaps
    let sig = re!(r"Digitally Signed:\s*(.+?)\s*,\s*(\d{2}/\d{2}/\d{4})").captures(&text);
    let member = sig.as_ref().map_or(String::new(), |c| c[1].to_string());
    let filed = sig.and_then(|c| mdy(&c[2]));
    let lines: Vec<&str> = text.lines().map(str::trim).filter(|l| !l.is_empty()).collect();
    let mut out: Vec<Trade> = Vec::new();
    let mut pending: Vec<&str> = Vec::new();
    let mut clean = false; // did the last block parse?
    for (i, line) in lines.iter().enumerate() {
        if NOISE.iter().any(|k| line.contains(k)) || skip.is_match(line) {
            pending.clear(); // page furniture ends a block
            continue;
        }
        let mut s = line.to_string();
        if let Some(next) = lines.get(i + 1).filter(|_| s.ends_with('-')) {
            let joined = format!("{s} {}", next.trim_start_matches(['$', ' '])); // "$1,000,001 -" / "$5,000,000"
            if tx.captures(&joined).is_some_and(|c| c.get(5).is_some()) {
                s = joined;
            }
        }
        if let Some(c) = tx.captures(&s) {
            let head = &s[..c.get(0).map_or(0, |m| m.start())];
            // asset lines start uppercase or with "(TICKER)"/"[ST]"; wrapped
            // description fragments do not
            let starts = |l: &&str| l.starts_with(|c: char| c.is_uppercase() || c == '(' || c == '[');
            let parts: Vec<&str> = pending.drain(..).chain([head]).map(str::trim).filter(starts).collect();
            let joined = parts.join(" ").split_whitespace().collect::<Vec<_>>().join(" ");
            let when = mdy(&c[2]);
            let (Some(a), Some(day)) = (asset.captures(&joined), when) else {
                clean = false;
                continue;
            };
            let amt = |i: usize| c.get(i).and_then(|m| m.as_str().replace(',', "").parse::<i64>().ok());
            let min = amt(4).unwrap_or(0);
            out.push(Trade {
                asset: a[1].trim().into(),
                ticker: a.get(2).map(|m| m.as_str().into()),
                atype: a[3].into(),
                txtype: match &c[1] {
                    "P" => "BUY",
                    "S" => "SELL",
                    _ => "EXCHANGE",
                },
                tx_date: day,
                notif_date: c.get(3).and_then(|m| mdy(m.as_str())).unwrap_or(day),
                min,
                max: amt(5).unwrap_or(min),
                desc: String::new(),
                filed,
                member: member.clone(),
                filing: Filing::default(),
            });
            clean = true;
        } else if let Some(c) = re!(r"^D\s*:\s*(.*)").captures(&s) {
            if let Some(t) = out.last_mut().filter(|_| clean) {
                t.desc = format!("{} {}", t.desc, &c[1]).trim().into();
            }
        } else {
            pending.push(line);
        }
    }
    out.retain(|t| t.atype == "ST" || t.atype == "OP");
    out
}

fn house_search(last: &str, year: i32) -> Res<Vec<Filing>> {
    let y = year.to_string();
    let form = [("LastName", last), ("FilingYear", y.as_str()), ("State", ""), ("District", "")];
    let page = post_form(&format!("{HOUSE}/FinancialDisclosure/ViewMemberSearchResult"), &SEC_UA, &form)?;
    let cell = |s: &str| re!(r"<[^>]+>").replace_all(s, "").split_whitespace().collect::<Vec<_>>().join(" ");
    let mut out = Vec::new();
    for row in re!(r"(?s)<tr[^>]*>(.*?)</tr>").captures_iter(&page) {
        let cells: Vec<String> = re!(r"(?s)<t[dh][^>]*>(.*?)</t[dh]>").captures_iter(&row[1]).map(|c| cell(&c[1])).collect();
        let link = re!(r#"(?i)href="([^"]*ptr-pdfs[^"]*/([^"/]+)\.pdf)""#).captures(&row[1]);
        if let (true, Some(l)) = (cells.len() >= 4, link) {
            out.push(Filing {
                member: cells[0].clone(),
                office: cells[1].clone(),
                id: l[2].into(),
                url: format!("{HOUSE}/{}", l[1].trim_start_matches('/')),
            });
        }
    }
    Ok(out)
}

/// The PDF reader panics on some malformed files: treat that as "no text".
fn pdf_text(raw: &[u8]) -> String {
    std::panic::catch_unwind(|| pdf_extract::extract_text_from_mem(raw).unwrap_or_default()).unwrap_or_default()
}

/// False when the Clerk's site was unreachable: the last good list stays up.
pub fn scan_congress() -> bool {
    static DONE: LazyLock<Mutex<HashMap<String, Arc<Vec<Trade>>>>> = LazyLock::new(Default::default); // immutable filings
    lock(&CONGRESS).scanning = true;
    let year = today().year();
    let mut seen = HashSet::new();
    let mut trades = Vec::new();
    let (mut asked, mut answered) = (0, 0);
    for last in TRACKED {
        for y in [year, year - 1] {
            let found = house_search(last, y);
            asked += 1;
            answered += usize::from(found.is_ok());
            for f in found.unwrap_or_default() {
                if !seen.insert(f.id.clone()) {
                    continue;
                }
                let hit = lock(&DONE).get(&f.id).cloned();
                let parsed = hit.or_else(|| {
                    let text = pdf_text(&http(&f.url, 30, &SEC_UA, "*/*").ok()?);
                    if text.is_empty() {
                        return None; // one bad download must not end the scan
                    }
                    let mut p = parse_ptr(&text);
                    for t in &mut p {
                        t.filing = f.clone();
                        if t.member.is_empty() {
                            t.member = f.member.clone();
                        }
                    }
                    let p = Arc::new(p);
                    lock(&DONE).insert(f.id.clone(), p.clone());
                    Some(p)
                });
                trades.extend(parsed.iter().flat_map(|p| p.iter().cloned()));
            }
        }
    }
    let ok = answered * 2 > asked;
    if !ok && (answered == 0 || !lock(&CONGRESS).trades.is_empty()) {
        lock(&CONGRESS).scanning = false;
        return false;
    }
    trades.sort_by_key(|t| std::cmp::Reverse((t.filed, t.notif_date)));
    *lock(&CONGRESS) = Congress { updated: Some(stamp()), scanning: false, trades };
    ok
}

pub fn congress(who: Option<&str>) -> Value {
    let c = lock(&CONGRESS);
    let w = who.unwrap_or("").trim().to_uppercase();
    let hits: Vec<&Trade> = c.trades.iter().filter(|t| t.member.to_uppercase().contains(&w)).collect();
    let row = |t: &&Trade| {
        json!({"asset": t.asset, "ticker": t.ticker, "atype": t.atype, "txtype": t.txtype,
               "tx_date": t.tx_date.to_string(), "notif_date": t.notif_date.to_string(),
               "amount_min": t.min, "amount_max": t.max, "desc": t.desc, "filed": t.filed.map(|d| d.to_string()),
               "member": t.member, "office": t.filing.office, "filing_id": t.filing.id, "pdf_url": t.filing.url})
    };
    json!({"source": "live", "updated": c.updated, "scanning": c.scanning, "tracked": TRACKED.len(), "count": hits.len(),
           "note": "OFFICIAL HOUSE CLERK PTRs — STOCK ACT DISCLOSURES, FILED 30-45 DAYS AFTER THE TRADE; HOUSE ONLY (SENATE eFD IS BEHIND SIGN-IN)",
           "trades": hits.iter().take(200).map(row).collect::<Vec<_>>()})
}

pub fn congress_top(days: i64) -> Value {
    json!({"source": "live", "days": days, "rows": top_bought(&lock(&CONGRESS).trades, days)})
}

/// Buys clustered by ticker over the window, most distinct buyers first.
pub fn top_bought(trades: &[Trade], days: i64) -> Vec<Value> {
    #[derive(Default)]
    struct Agg<'a> {
        asset: &'a str,
        buyers: HashSet<&'a str>,
        buys: i64,
        sells: i64,
        mid: f64,
        last: Option<NaiveDate>,
    }
    let cutoff = add_days(today(), -days);
    let mut agg: IndexMap<&str, Agg> = IndexMap::new();
    for t in trades.iter().filter(|t| t.tx_date >= cutoff) {
        let Some(tk) = &t.ticker else { continue };
        let a = agg.entry(tk).or_insert_with(|| Agg { asset: &t.asset, ..Default::default() });
        match t.txtype {
            "BUY" => {
                a.buys += 1;
                a.buyers.insert(&t.member);
                a.mid += (t.min + t.max) as f64 / 2.0;
                a.last = a.last.max(Some(t.tx_date));
            }
            "SELL" => a.sells += 1,
            _ => {} // an exchange is neither
        }
    }
    let mut v: Vec<_> = agg.into_iter().collect();
    v.sort_by(|(_, a), (_, b)| b.buyers.len().cmp(&a.buyers.len()).then(b.mid.total_cmp(&a.mid)));
    v.into_iter()
        .map(|(t, a)| {
            json!({"ticker": t, "asset": a.asset, "buyers": a.buyers.len(), "buys": a.buys, "sells": a.sells,
                   "buy_mid": a.mid, "last_buy": a.last.map(|d| d.to_string()), "net": a.buys - a.sells})
        })
        .collect()
}

// === Form 4 insider buys ===========================================================

const WINDOW: i64 = 21;

pub struct Form4 {
    pub owner: String,
    pub role: String,
    pub issuer: String,
    pub ticker: String,
    /// (shares, price, date)
    pub buys: Vec<(f64, Option<f64>, Option<NaiveDate>)>,
}

/// Open-market purchases (code P, acquired) in one ownership document.
pub fn parse_form4(xml: &str) -> Option<Form4> {
    let doc = Document::parse(xml).ok()?;
    let find = |n: &str| doc.descendants().find(|x| name(*x) == n);
    let mut buys = Vec::new();
    for tx in doc.descendants().filter(|n| name(*n) == "nonDerivativeTransaction") {
        let at = |n: &str| tx.descendants().find(|x| name(*x) == n);
        let val = |n: &str| at(n).map_or("", |x| child_text(x, "value"));
        let shares = num_str(val("transactionShares")).unwrap_or(0.0);
        let code = at("transactionCode").and_then(|x| x.text()).unwrap_or("").trim();
        if code == "P" && ["A", "1"].contains(&val("transactionAcquiredDisposedCode")) && shares > 0.0 {
            let d = val("transactionDate");
            let day = d.get(..10).and_then(iso).or_else(|| mdy(d));
            buys.push((shares, num_str(val("transactionPricePerShare")), day));
        }
    }
    if buys.is_empty() {
        return None;
    }
    let rel = |n: &str| find("reportingOwnerRelationship").map_or("", |r| child_text(r, n));
    let yes = |n: &str| ["1", "true"].contains(&rel(n).to_lowercase().as_str()); // xs:boolean has both spellings
    let role = if yes("isDirector") {
        "Director".into()
    } else if yes("isTenPercentOwner") {
        "10% Owner".into()
    } else if !rel("officerTitle").is_empty() {
        format!("Officer ({})", rel("officerTitle"))
    } else {
        "Insider".into()
    };
    let owner = find("rptOwnerName").and_then(|n| n.text()).unwrap_or("").trim();
    let iss = |n: &str| find("issuer").map_or("", |i| child_text(i, n)).to_string();
    Some(Form4 {
        owner: if owner.is_empty() { "Insider".into() } else { owner.into() },
        role,
        issuer: iss("issuerName"),
        ticker: iss("issuerTradingSymbol"),
        buys,
    })
}

/// All EDGAR archive requests go through one paced queue (fair access).
fn archive(url: &str) -> Res<Vec<u8>> {
    static LAST: Mutex<f64> = Mutex::new(0.0);
    let mut last = lock(&LAST);
    sleep((0.25 - (now() - *last)).clamp(0.0, 0.25));
    let got = http(url, 20, &SEC_UA, "*/*");
    if matches!(&got, Err(e) if e.status == Some(403) || e.status == Some(429)) {
        sleep(3.0); // throttled: slow the whole queue
    }
    *last = now();
    Ok(got?)
}

fn folder(cik: u64, acc: &str) -> String {
    format!("https://www.sec.gov/Archives/edgar/data/{cik}/{}", acc.replace('-', ""))
}

fn xml_files(cik: u64, acc: &str) -> Res<Vec<String>> {
    let idx: Value = serde_json::from_slice(&archive(&format!("{}/index.json", folder(cik, acc)))?).map_err(|e| e.to_string())?;
    let names = rows(&idx["directory"], "item").iter().map(|i| gs(i, "name").to_string());
    Ok(names.filter(|n| n.to_lowercase().ends_with(".xml")).collect())
}

/// Err when the fetch failed (retried next scan); Ok(None) when parsed but empty.
fn form4(cik: u64, acc: &str) -> Res<Arc<Option<Form4>>> {
    static DONE: LazyLock<Mutex<HashMap<String, Arc<Option<Form4>>>>> = LazyLock::new(Default::default);
    if let Some(f) = lock(&DONE).get(acc) {
        return Ok(f.clone());
    }
    let xmls = xml_files(cik, acc)?;
    let pick = xmls.iter().find(|n| n.to_lowercase().contains("primary_doc")).or(xmls.first());
    let parsed = match pick {
        Some(n) => parse_form4(&String::from_utf8_lossy(&archive(&format!("{}/{n}", folder(cik, acc)))?)),
        None => None,
    };
    let f = Arc::new(parsed);
    lock(&DONE).insert(acc.into(), f.clone());
    Ok(f)
}

/// (accession, filed, period) of a filer's recent filings of one form type.
fn submissions(cik: u64, form: &str) -> Res<Vec<(String, String, String)>> {
    let d = sec_json(&format!("https://data.sec.gov/submissions/CIK{cik:010}.json"), 15)?;
    let r = &d["filings"]["recent"];
    let at = |k: &str, i: usize| r[k][i].as_str().unwrap_or("").to_string();
    let hits = rows(r, "form").iter().enumerate().filter(|(_, f)| *f == form);
    Ok(hits.map(|(i, _)| (at("accessionNumber", i), at("filingDate", i), at("reportDate", i))).collect())
}

static INSIDERS: LazyLock<Mutex<Value>> = LazyLock::new(|| {
    Mutex::new(json!({
        "source": "live", "note": "SEC FORM 4 — OPEN-MARKET INSIDER PURCHASES (CODE P), TRAILING 21 DAYS, TERMINAL UNIVERSE",
        "updated": null, "scanning": false, "count": 0, "forms": 0, "failed": 0, "issuers": 0, "clusters": [], "trades": []
    }))
});

pub fn insiders() -> Value {
    lock(&INSIDERS).clone()
}

pub fn scan_insiders() -> bool {
    let Ok(master) = sec_master() else { return false };
    lock(&INSIDERS)["scanning"] = json!(true);
    let issuers: Vec<(String, u64)> = {
        let m = market();
        let eq = m.uni.values().filter(|i| i.kind == "eq" && i.sector != "ETF");
        eq.filter_map(|i| Some((code(&i.symbol).to_string(), master.get(code(&i.symbol))?.cik))).collect()
    };
    let cutoff = add_days(today(), -WINDOW);
    let from = add_days(cutoff, -7).to_string();
    let per_issuer = par_map(&issuers, 4, |(ticker, cik)| {
        let (mut out, mut forms, mut failed) = (Vec::new(), 0, 0);
        let Ok(list) = submissions(*cik, "4") else { return (out, 0, 0, false) };
        for (acc, filed, _) in list {
            if filed < from {
                continue;
            }
            forms += 1;
            let Ok(f) = form4(*cik, &acc) else {
                failed += 1;
                continue;
            };
            let Some(f) = &*f else { continue };
            for (shares, px, day) in &f.buys {
                let Some(d) = day.or_else(|| iso(&filed)).filter(|d| *d >= cutoff) else { continue };
                let tk = if f.ticker.is_empty() { ticker } else { &f.ticker };
                out.push(json!({"ticker": tk, "issuer": f.issuer, "owner": f.owner, "role": f.role, "shares": shares,
                    "px": px, "value": shares * px.unwrap_or(0.0), "tx_date": d.to_string(), "filed": filed, "adsh": acc,
                    "url": format!("{}/{acc}-index.htm", folder(*cik, &acc))}));
            }
        }
        (out, forms, failed, true)
    });
    // SEC unreachable for most companies: keep the last good scan
    let ok = per_issuer.iter().filter(|r| r.3).count() * 2 > issuers.len();
    if !ok {
        lock(&INSIDERS)["scanning"] = json!(false);
        return false;
    }
    let (forms, failed) = per_issuer.iter().fold((0, 0), |a, r| (a.0 + r.1, a.1 + r.2));
    let mut trades: Vec<Value> = per_issuer.into_iter().flat_map(|r| r.0).collect();
    trades.sort_by(|a, b| (gs(b, "filed"), gs(b, "tx_date")).cmp(&(gs(a, "filed"), gs(a, "tx_date"))));
    let clusters = clusters(&trades);
    let mut s = lock(&INSIDERS);
    s["updated"] = json!(stamp());
    s["scanning"] = json!(false);
    s["count"] = json!(trades.len());
    s["forms"] = json!(forms);
    s["failed"] = json!(failed);
    s["issuers"] = json!(issuers.len());
    s["clusters"] = json!(clusters);
    trades.truncate(250);
    s["trades"] = json!(trades);
    true
}

/// Several insiders buying the same name is the headline signal.
fn clusters(trades: &[Value]) -> Vec<Value> {
    let mut by: IndexMap<&str, Vec<&Value>> = IndexMap::new();
    for t in trades {
        by.entry(gs(t, "ticker")).or_default().push(t);
    }
    let mut out: Vec<(usize, f64, Value)> = by
        .into_iter()
        .map(|(tk, ts)| {
            let owners = ts.iter().map(|t| gs(t, "owner")).collect::<HashSet<_>>().len();
            let value: f64 = ts.iter().filter_map(|t| gf(t, "value")).sum();
            let last = ts.iter().map(|t| gs(t, "tx_date")).max();
            let row = json!({"ticker": tk, "issuer": gs(ts[0], "issuer"), "owners": owners, "buys": ts.len(),
                             "value": value, "last": last});
            (owners, value, row)
        })
        .collect();
    out.sort_by(|a, b| b.0.cmp(&a.0).then(b.1.total_cmp(&a.1)));
    out.into_iter().take(12).map(|c| c.2).collect()
}

// === 13F holdings ====================================================================

const FUNDS: [(&str, u64, &str); 20] = [
    ("BERKSHIRE", 1067983, "Berkshire Hathaway"),
    ("BRIDGEWATER", 1350694, "Bridgewater Associates"),
    ("CITADEL", 1423053, "Citadel Advisors"),
    ("MILLENNIUM", 1273087, "Millennium Management"),
    ("POINT72", 1603466, "Point72 Asset Management"),
    ("APPALOOSA", 1656456, "Appaloosa Management"),
    ("SOROS", 1029160, "Soros Fund Management"),
    ("PERSHING", 2026053, "Pershing Square"),
    ("COATUE", 1135730, "Coatue Management"),
    ("TIGER", 1167483, "Tiger Global"),
    ("THIRDPOINT", 1040273, "Third Point"),
    ("D1", 1747057, "D1 Capital Partners"),
    ("LONEPINE", 1061165, "Lone Pine Capital"),
    ("VIKING", 1103804, "Viking Global Investors"),
    ("TUDOR", 923093, "Tudor Investment"),
    ("ELLIOTT", 1791786, "Elliott Investment Management"),
    ("TWOSIGMA", 1179392, "Two Sigma Investments"),
    ("KINGSTREET", 1218199, "King Street Capital"),
    ("FARALLON", 909661, "Farallon Capital"),
    ("RENAISSANCE", 1037389, "Renaissance Technologies"),
];

#[derive(Clone, Debug, Default)]
pub struct Position {
    pub issuer: String,
    pub class: String,
    pub option: bool,
    pub shares: f64,
    pub value: f64,
}

pub type Positions = IndexMap<String, Position>;
type Filed = Arc<Vec<(String, String, String)>>;

/// Holdings keyed by CUSIP. Option rows reuse the stock's CUSIP, so they get
/// their own key: a put is not a long holding.
pub fn parse_infotable(xml: &str) -> Res<Positions> {
    let doc = Document::parse(xml).map_err(|e| e.to_string())?;
    let mut out = Positions::new();
    for t in doc.descendants().filter(|n| name(*n) == "infoTable") {
        let issuer = child_text(t, "nameOfIssuer");
        let shares = t.children().find(|n| name(*n) == "shrsOrPrnAmt").map_or("", |s| child_text(s, "sshPrnamt"));
        let f = |s: &str| if s.is_empty() { Some(0.0) } else { s.parse::<f64>().ok() };
        let (Some(shares), Some(value)) = (f(shares), f(child_text(t, "value"))) else { continue };
        if issuer.is_empty() {
            continue;
        }
        let (class, cusip, opt) = (child_text(t, "titleOfClass"), child_text(t, "cusip"), child_text(t, "putCall").to_uppercase());
        let mut key = if cusip.is_empty() { format!("?{}|{class}", issuer.to_lowercase()) } else { cusip.into() };
        let mut class = class.to_string();
        if !opt.is_empty() {
            key = format!("{key}|{opt}");
            class = format!("{class} {opt}").trim().into();
        }
        let new = || Position { issuer: issuer.into(), class, option: !opt.is_empty(), ..Default::default() };
        let p = out.entry(key).or_insert_with(new);
        p.shares += shares;
        p.value += value;
    }
    Ok(out)
}

fn thirteenfs(cik: u64) -> Res<Filed> {
    static CACHE: LazyLock<Mutex<HashMap<u64, (f64, Filed)>>> = LazyLock::new(Default::default);
    if let Some((t, f)) = lock(&CACHE).get(&cik) {
        if now() - t < 86400.0 {
            return Ok(f.clone());
        }
    }
    let f = Arc::new(submissions(cik, "13F-HR")?);
    lock(&CACHE).insert(cik, (now(), f.clone()));
    Ok(f)
}

fn positions(cik: u64, acc: &str) -> Res<Arc<Positions>> {
    static CACHE: LazyLock<Mutex<IndexMap<String, Arc<Positions>>>> = LazyLock::new(Default::default);
    if let Some(p) = lock(&CACHE).get(acc) {
        return Ok(p.clone()); // filings are immutable
    }
    let mut xmls = xml_files(cik, acc)?;
    xmls.retain(|n| !n.to_lowercase().contains("primary_doc"));
    let pick = xmls.iter().find(|n| n.to_lowercase().contains("infotable")).or(xmls.first());
    let Some(n) = pick else { return Ok(Default::default()) };
    let raw = archive(&format!("{}/{n}", folder(cik, acc)))?;
    let p = Arc::new(parse_infotable(&String::from_utf8_lossy(&raw))?);
    let mut c = lock(&CACHE);
    while c.len() >= 60 {
        c.shift_remove_index(0);
    }
    c.insert(acc.into(), p.clone());
    Ok(p)
}

/// What changed between two quarters: NEW/ADDED by current value, TRIMMED/
/// EXITED by prior value, biggest first.
pub fn diff_positions(new: &Positions, old: &Positions) -> Vec<Value> {
    let keys: BTreeSet<&String> = new.keys().chain(old.keys()).collect();
    let mut out: Vec<(f64, Value)> = Vec::new();
    for k in keys {
        let (n, o) = (new.get(k), old.get(k));
        let sh = |p: Option<&Position>| p.map_or(0.0, |p| p.shares);
        let val = |p: Option<&Position>| p.map_or(0.0, |p| p.value);
        let (ns, os) = (sh(n), sh(o));
        if n.is_some() && o.is_some() && (ns - os).abs() < 1.0 {
            continue;
        }
        let (tag, weight) = match (n, o) {
            (_, None) => ("NEW", val(n)),
            (None, _) => ("EXITED", val(o)),
            _ if ns > os => ("ADDED", val(n)),
            _ => ("TRIMMED", val(o)),
        };
        let Some(label) = n.or(o) else { continue };
        let pct = (os != 0.0).then(|| rd((ns - os) / os * 100.0, 1));
        out.push((
            weight,
            json!({"issuer": label.issuer, "class": label.class, "shares": ri(ns), "prev_shares": ri(os),
                   "delta": ri(ns - os), "pct": pct, "value": ri(val(n)), "prev_value": ri(val(o)), "tag": tag}),
        ));
    }
    out.sort_by(|a, b| b.0.total_cmp(&a.0));
    out.into_iter().map(|r| r.1).collect()
}

/// One fund's holdings and quarter-over-quarter activity. None if unknown.
pub fn whale(key: &str) -> Option<Value> {
    let key = key.to_uppercase();
    let (_, cik, fund) = *FUNDS.iter().find(|f| f.0 == key)?;
    let mut out = json!({"fund": key, "name": fund, "cik": format!("{cik:010}"), "source": "live",
                         "note": "SEC 13F-HR — quarter-end holdings, filed ~45 days after quarter end"});
    let fail = |mut o: Value, why: &str| {
        o["error"] = json!(why);
        Some(o)
    };
    let Ok(filings) = thirteenfs(cik) else { return fail(out, "SEC FILINGS FETCH FAILED") };
    let Some((acc, filed, period)) = filings.first() else { return fail(out, "NO 13F FILINGS FOUND") };
    let Ok(latest) = positions(cik, acc) else { return fail(out, "SEC HOLDINGS TABLE FETCH FAILED") };
    let mut held: Vec<&Position> = latest.values().collect();
    held.sort_by(|a, b| b.value.total_cmp(&a.value));
    out["period"] = json!(period);
    out["filed"] = json!(filed);
    out["filing_url"] = json!(format!("{}/{acc}-index.htm", folder(cik, acc)));
    out["total_value"] = json!(ri(held.iter().map(|p| p.value).sum()));
    out["n_positions"] = json!(held.len());
    let row = |p: &&Position| json!({"issuer": p.issuer, "class": p.class, "shares": ri(p.shares), "value": ri(p.value)});
    out["positions"] = held.iter().take(40).map(row).collect();
    // holdings still stand when the prior quarter cannot be read
    let prior = filings.get(1).and_then(|f| Some((f, positions(cik, &f.0).ok().filter(|p| !p.is_empty())?)));
    if let Some((f, prior)) = prior {
        let act = diff_positions(&latest, &prior);
        for (k, tag) in [("n_new", "NEW"), ("n_added", "ADDED"), ("n_trimmed", "TRIMMED"), ("n_exited", "EXITED")] {
            out[k] = json!(act.iter().filter(|a| a["tag"] == tag).count());
        }
        out["prior_period"] = json!(f.2);
        out["activity"] = json!(act.into_iter().take(40).collect::<Vec<_>>());
    }
    Some(out)
}

pub fn whales() -> Value {
    let list = par_map(&FUNDS, 6, |(key, cik, fund)| {
        let f = thirteenfs(*cik).ok().and_then(|f| f.first().cloned());
        json!({"fund": key, "name": fund, "cik": format!("{cik:010}"), "filed": f.as_ref().map(|x| &x.1),
               "period": f.as_ref().map(|x| &x.2)})
    });
    json!({"source": "live", "note": "SEC 13F-HR — quarter-end institutional holdings", "funds": list})
}

pub fn norm_name(s: &str) -> String {
    const STOP: [&str; 23] = [
        "INC", "INCORPORATED", "CORP", "CORPORATION", "LTD", "LIMITED", "PLC", "CO", "COMPANY", "COS", "LP", "LLC", "COM",
        "NEW", "CL", "CLASS", "ADR", "SPONSORED", "DEPOSITARY", "SHARES", "ORD", "SHS", "THE",
    ];
    let up = s.to_uppercase();
    let words = up.split(|c: char| !c.is_ascii_alphanumeric()).filter(|w| !w.is_empty() && !STOP.contains(w));
    let full = |w| match w {
        "FINL" => "FINANCIAL",
        "MFG" => "MANUFACTURING",
        "PHARM" => "PHARMACEUTICALS",
        "TECH" => "TECHNOLOGY",
        "TECHN" => "TECHNOLOGIES",
        "COMMS" => "COMMUNICATIONS",
        "INTL" => "INTERNATIONAL",
        "HLDGS" => "HOLDINGS",
        "ENRGY" => "ENERGY",
        w => w,
    };
    words.map(full).collect::<Vec<_>>().join(" ")
}

/// Issuer name -> ticker. 13F truncates long names, so a prefix also matches.
struct Names<'a> {
    exact: HashMap<String, &'a str>,
    sorted: BTreeMap<String, Vec<(String, &'a str)>>,
}

impl<'a> Names<'a> {
    fn new(master: &'a Master) -> Self {
        let mut n = Names { exact: HashMap::new(), sorted: BTreeMap::new() };
        for (t, c) in master {
            let title = norm_name(&c.title);
            if !title.is_empty() {
                n.sorted.entry(head(&title, 6)).or_default().push((title.clone(), t));
                n.exact.entry(title).or_insert(t);
            }
        }
        n
    }

    fn find(&self, n: &str) -> Option<&'a str> {
        if let Some(t) = self.exact.get(n) {
            return Some(t);
        }
        if n.len() < 10 {
            return None;
        }
        let near = self.sorted.get(&head(n, 6))?;
        near.iter().find(|(c, _)| c.starts_with(n) || n.starts_with(c.as_str())).map(|x| x.1)
    }
}

static OVERLAP: Mutex<Option<Value>> = Mutex::new(None);

/// Stocks held in common across the tracked funds' latest filings.
pub fn build_overlap() -> bool {
    #[derive(Default)]
    struct Held {
        issuer: String,
        ticker: Option<String>,
        funds: BTreeSet<&'static str>,
        value: f64,
    }
    let Ok(master) = sec_master() else { return false };
    let names = Names::new(&master);
    let mut held: IndexMap<String, Held> = IndexMap::new();
    let mut used = 0;
    for (key, cik, _) in FUNDS {
        let latest = thirteenfs(cik).ok().and_then(|f| f.first().cloned());
        let Some(pos) = latest.and_then(|f| positions(cik, &f.0).ok()).filter(|p| !p.is_empty()) else { continue };
        used += 1;
        for p in pos.values().filter(|p| !p.option) {
            let n = norm_name(&p.issuer);
            if n.is_empty() {
                continue;
            }
            let ticker = names.find(&n).map(String::from);
            let h = held.entry(n).or_insert_with(|| Held { issuer: p.issuer.clone(), ..Default::default() });
            h.ticker = h.ticker.take().or(ticker);
            h.funds.insert(key);
            h.value += p.value;
        }
    }
    if used * 2 < FUNDS.len() && (used == 0 || lock(&OVERLAP).is_some()) {
        return false; // SEC unreachable: keep the last build
    }
    let mut v: Vec<Held> = held.into_values().collect();
    v.sort_by(|a, b| b.funds.len().cmp(&a.funds.len()).then(b.value.total_cmp(&a.value)));
    let matched = v.iter().filter(|h| h.ticker.is_some()).count();
    let top: Vec<Value> = v
        .iter()
        .take(300)
        .map(|h| json!({"ticker": h.ticker, "issuer": h.issuer, "n": h.funds.len(), "funds": h.funds, "value": ri(h.value)}))
        .collect();
    *lock(&OVERLAP) = Some(json!({
        "source": "live", "updated": stamp(), "funds_scanned": FUNDS.len(), "funds_used": used, "matched": matched,
        "note": "COMMON HOLDINGS ACROSS TRACKED WHALE FUNDS — EACH FUND'S LATEST 13F QUARTER, SO PERIODS CAN DIFFER",
        "stocks": v.len(), "rows": top, "scanning": false,
    }));    used * 2 >= FUNDS.len()

}

pub fn overlap() -> Value {
    lock(&OVERLAP).clone().unwrap_or_else(|| {
        json!({"source": "live", "scanning": true, "rows": [], "note": "FIRST OVERLAP BUILD IN PROGRESS — RETRY IN A MINUTE"})
    })
}

// === XBRL fundamentals =================================================================

/// Filers use different tags for the same idea and switch over time, so every
/// alias is merged. A missing concept stays blank.
const CONCEPTS: [(&str, &[&str]); 8] = [
    (
        "revenue",
        &[
            "Revenues",
            "RevenueFromContractWithCustomerExcludingAssessedTax",
            "RevenueFromContractWithCustomerIncludingAssessedTax",
            "SalesRevenueNet",
            "RegulatedAndUnregulatedOperatingRevenue",
        ],
    ),
    ("gross_profit", &["GrossProfit"]),
    ("net_income", &["NetIncomeLoss"]),
    ("eps", &["EarningsPerShareDiluted"]),
    ("assets", &["Assets"]),
    ("cash", &["CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"]),
    ("debt", &["LongTermDebtNoncurrent"]),
    ("equity", &["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"]),
];

#[derive(Clone, Debug)]
struct Fact {
    start: Option<NaiveDate>,
    end: NaiveDate,
    val: f64,
    form: String,
    fy: Option<i64>,
    filed: String,
}

/// Just the concepts used here: the raw file runs to tens of MB parsed.
#[derive(Default, Debug)]
pub struct Facts {
    by: HashMap<&'static str, Vec<Fact>>,
    shares_out: Option<f64>,
}

/// One value per period end.
#[derive(Clone, Debug)]
struct Point {
    end: NaiveDate,
    val: f64,
    fy: i64,
}

#[derive(Clone, Copy, PartialEq)]
enum Kind {
    Annual,
    Quarter,
    /// Balance-sheet dates; `true` also accepts 10-Q filings.
    Instant(bool),
}

impl Facts {
    pub fn parse(d: &Value) -> Facts {
        let mut f = Facts::default();
        for (key, tags) in CONCEPTS {
            let list = f.by.entry(key).or_default();
            for tag in tags {
                for tax in ["us-gaap", "ifrs-full"] {
                    let Some(units) = d["facts"][tax][tag]["units"].as_object() else { continue };
                    let Some(rows) = units.get("USD/shares").or_else(|| units.values().next()) else { continue };
                    list.extend(rows.as_array().into_iter().flatten().filter_map(|e| {
                        Some(Fact {
                            start: iso(gs(e, "start")),
                            end: iso(gs(e, "end"))?,
                            val: gf(e, "val")?,
                            form: gs(e, "form").into(),
                            fy: e["fy"].as_i64(),
                            filed: gs(e, "filed").into(),
                        })
                    }));
                }
            }
        }
        let units = d["facts"]["dei"]["EntityCommonStockSharesOutstanding"]["units"].as_object();
        let list = units.and_then(|u| u.values().next()).and_then(Value::as_array);
        f.shares_out = list.and_then(|a| gf(a.last()?, "val"));
        f
    }

    /// Latest `n` periods, oldest first; the newest filing wins per period.
    fn pick(&self, key: &str, kind: Kind, n: usize) -> Vec<Point> {
        let mut best: BTreeMap<NaiveDate, &Fact> = BTreeMap::new();
        for e in self.by.get(key).into_iter().flatten() {
            let days = e.start.map(|s| (e.end - s).num_days());
            let fits = match kind {
                Kind::Annual => e.form == "10-K" && days.is_some_and(|d| d >= 330),
                Kind::Quarter => e.form == "10-Q" && days.is_some_and(|d| (60..=120).contains(&d)),
                Kind::Instant(q) => days.is_none() && (e.form == "10-K" || q && e.form == "10-Q"),
            };
            if fits && best.get(&e.end).is_none_or(|b| e.filed >= b.filed) {
                best.insert(e.end, e);
            }
        }
        let skip = best.len().saturating_sub(n);
        let point = |(end, e): (NaiveDate, &Fact)| Point { end, val: e.val, fy: e.fy.unwrap_or(end.year() as i64) };
        best.into_iter().skip(skip).map(point).collect()
    }

    /// First non-empty view in order.
    fn first(&self, key: &str, tries: &[(Kind, usize)]) -> Vec<Point> {
        tries.iter().map(|(k, n)| self.pick(key, *k, *n)).find(|v| !v.is_empty()).unwrap_or_default()
    }

    fn annual(&self, key: &str, n: usize) -> Vec<Point> {
        self.first(key, &[(Kind::Annual, n), (Kind::Instant(false), n + 2), (Kind::Instant(true), n + 2)])
    }

    fn quarterly(&self, key: &str) -> Vec<Point> {
        self.first(key, &[(Kind::Quarter, 8), (Kind::Instant(true), 8)])
    }

    /// Last fiscal year, or four consecutive 10-Q quarters (10-Qs never cover
    /// Q4, so four of them can span more than a year: then nothing).
    fn year_or_ttm(&self, key: &str) -> Option<(f64, String)> {
        if let Some(p) = self.annual(key, 1).last() {
            return Some((p.val, p.fy.to_string()));
        }
        let q = self.quarterly(key);
        let four = q.get(q.len().checked_sub(4)?..)?;
        ((four[3].end - four[0].end).num_days() < 300).then(|| (four.iter().map(|p| p.val).sum(), "TTM".into()))
    }
}

fn facts(cik: u64) -> Res<Arc<Facts>> {
    static CACHE: LazyLock<Mutex<HashMap<u64, (f64, Arc<Facts>)>>> = LazyLock::new(Default::default);
    if let Some((t, f)) = lock(&CACHE).get(&cik) {
        if now() - t < 86400.0 {
            return Ok(f.clone());
        }
    }
    let f = Arc::new(Facts::parse(&sec_json(&format!("https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010}.json"), 40)?));
    lock(&CACHE).insert(cik, (now(), f.clone()));
    Ok(f)
}

/// Statement table: (year labels, rows, quarterly fallback used).
fn statements(f: &Facts) -> (Vec<String>, Vec<Value>, bool) {
    let mut ends: Vec<NaiveDate> = f.annual("revenue", 6).iter().map(|p| p.end).collect();
    let quarterly = ends.is_empty(); // filer publishes no 10-K facts: show quarters
    if quarterly {
        let q = f.quarterly("revenue");
        ends = q[q.len().saturating_sub(6)..].iter().map(|p| p.end).collect();
    }
    let table = [
        ("Revenue", "revenue", true),
        ("Gross Profit", "gross_profit", true),
        ("Net Income", "net_income", true),
        ("EPS (diluted)", "eps", true),
        ("Total Assets", "assets", false),
        ("Cash", "cash", false),
        ("Total Debt", "debt", false),
        ("Equity", "equity", false),
    ];
    let out = table.map(|(label, key, flow)| {
        let pts = if quarterly { f.quarterly(key) } else { f.annual(key, 6) };
        // a flow belongs to exactly one period; a balance-sheet date may sit a
        // few days off the period end
        let tol = if flow { 0 } else { 45 };
        let at = |d: &NaiveDate| {
            let near = pts.iter().min_by_key(|p| (p.end - *d).num_days().abs())?;
            ((near.end - *d).num_days().abs() <= tol).then_some(near.val)
        };
        let vals: Vec<Option<f64>> = ends.iter().map(at).collect();
        json!({"label": label, "vals": vals, "fmt": if key == "eps" { "eps" } else { "usd" }})
    });
    (ends.iter().map(|d| d.year().to_string()).collect(), out.to_vec(), quarterly && !ends.is_empty())
}

/// Fundamentals and sector comps. Ok(None) for anything without 10-K facts.
pub fn fundamentals(sym: &str) -> Res<Option<Value>> {
    let peers: Vec<(String, String, Option<f64>)> = {
        let mut m = market();
        let Some(me) = m.uni.get(sym).filter(|i| i.kind == "eq" && i.sector != "ETF").cloned() else { return Ok(None) };
        let mut p: Vec<_> = m.uni.values().filter(|i| i.kind == "eq" && i.sector == me.sector && i.symbol != sym).collect();
        p.sort_by(|a, b| b.cap.unwrap_or(0.0).total_cmp(&a.cap.unwrap_or(0.0)));
        let mut list = vec![(sym.to_string(), me.name)];
        list.extend(p.iter().take(5).map(|i| (i.symbol.clone(), i.name.clone())));
        list.into_iter()
            .map(|(s, n)| {
                let cap = m.quote(&s).and_then(|q| gf(&q, "cap")).filter(|c| *c != 0.0);
                (s, n, cap)
            })
            .collect()
    };
    let master = sec_master()?;
    let Some(cik) = master.get(code(sym)).map(|c| c.cik) else { return Ok(None) };
    let f = facts(cik)?;
    let (years, table, fallback) = statements(&f);
    let revenue = f.quarterly("revenue");
    let quarters: Vec<Value> = f
        .quarterly("eps")
        .iter()
        .map(|q| {
            let rev = revenue.iter().find(|r| r.end == q.end).map(|r| r.val);
            json!({"end": q.end.to_string(), "eps": q.val, "revenue": rev})
        })
        .collect();
    let mut comps: Vec<(bool, f64, Value)> = par_map(&peers, 4, |(s, n, cap)| {
        let f = facts(master.get(code(s))?.cik).ok()?;
        let rev = f.year_or_ttm("revenue");
        let ni = f.year_or_ttm("net_income").map(|x| x.0);
        let eq = f.annual("equity", 1).last().map(|p| p.val);
        let debt = f.annual("debt", 1).last().map(|p| p.val);
        let ratio = |a: Option<f64>, b: Option<f64>, d| Some(rd(a? / b.filter(|b| *b > 0.0)?, d));
        let row = json!({"ticker": code(s), "name": n, "fy": rev.as_ref().map_or("—", |r| r.1.as_str()), "mktcap": cap,
                         "revenue": rev.as_ref().map(|r| r.0), "net_income": ni, "equity": eq,
                         "pe": ratio(*cap, ni, 1), "ps": ratio(*cap, rev.as_ref().map(|r| r.0), 1), "pb": ratio(*cap, eq, 1),
                         "de": ratio(debt, eq, 2)});
        Some((s != sym, cap.unwrap_or(0.0), row))
    })
    .into_iter()
    .flatten()
    .collect();
    comps.sort_by(|a, b| a.0.cmp(&b.0).then(b.1.total_cmp(&a.1)));
    let mut note = "AS-FILED SEC XBRL (10-K/10-Q) — MISSING CONCEPTS STAY BLANK; MULTIPLES USE LIVE MARKET CAP OVER LATEST FISCAL YEAR".to_string();
    if fallback {
        note = format!("FILER PUBLISHES NO 10-K FACTS — SHOWING AS-FILED 10-Q QUARTERS; {note}");
    }
    Ok(Some(json!({
        "source": "live", "name": peers[0].1, "ticker": code(sym), "cik": format!("{cik:010}"),
        "quarterly_fallback": fallback, "note": note, "years": years, "rows": table, "quarters": quarters,
        "shares_out": f.shares_out, "comps": comps.into_iter().map(|c| c.2).collect::<Vec<_>>(),
    })))
}

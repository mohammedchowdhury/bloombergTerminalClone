//! Bloomberg Terminal clone server: web client, REST API and a live event
//! stream in one binary. Env: PORT=8337 HOST=127.0.0.1 BLOOM_DATA=live|auto|sim

#![recursion_limit = "256"]

mod alpha;
mod bonds;
mod desk;
mod eco;
mod feeds;
mod filings;
mod hub;
mod live;
mod market;
mod news;
mod options;
mod prefs;
mod server;
#[cfg(test)]
mod tests;
mod util;

use market::{market, Mode};
use std::path::PathBuf;
use util::*;

/// Project folder (the one holding web/), looked up from the working directory
/// and from the binary. None when running as a lone binary.
fn project_root() -> Option<PathBuf> {
    if let Ok(r) = std::env::var("BLOOM_ROOT") {
        return Some(r.into());
    }
    let starts = [std::env::current_dir().ok(), std::env::current_exe().ok()];
    let has_web = |p: &&std::path::Path| p.join("web/index.html").is_file() && p.join("rust/Cargo.toml").is_file();
    starts.iter().flatten().find_map(|s| s.ancestors().find(has_web).map(PathBuf::from))
}

fn main() {
    let env = |k: &str, d: &str| std::env::var(k).unwrap_or_else(|_| d.into());
    let mode = match env("BLOOM_DATA", "live").to_lowercase().as_str() {
        "sim" => Mode::Sim,
        "auto" => Mode::Auto,
        _ => Mode::Live,
    };
    let _ = market::MODE.set(mode);
    let root = project_root();
    let home = PathBuf::from(env("HOME", ".")).join(".bloombergterminal/data");
    let data = std::env::var("BLOOM_DATA_DIR").map(PathBuf::from);
    let data = data.unwrap_or_else(|_| root.as_ref().map_or(home, |r| r.join("data")));
    let _ = prefs::DATA_DIR.set(data);
    let _ = server::WEB.set(root.map(|r| r.join("web")));

    // take the port first: a second copy should fail fast, not poll the feeds
    let (host, port) = (env("HOST", "127.0.0.1"), env("PORT", "8337"));
    let listener = match std::net::TcpListener::bind(format!("{}:{port}", if host == "::1" { "[::1]" } else { &host })) {
        Ok(l) => l,
        Err(e) => {
            eprintln!("cannot listen on {host}:{port}: {e}");
            std::process::exit(1);
        }
    };

    let restored = market().restore_discovered(&prefs::get("discovered"));
    if restored > 0 {
        eprintln!("discovered symbols restored: {restored}");
    }
    if mode != Mode::Sim {
        eprintln!("live data: first poll applied {} quotes", live::poll()); // real prices before anything is served
    }
    hub::load_alerts();
    alpha::start_autorefresh();
    every(1.0, "tick", || {
        market().tick();
        hub::tick();
    });
    if mode != Mode::Sim {
        std::thread::spawn(|| {
            sleep(25.0);
            every(25.0, "live poll", || {
                hub::note_poll(live::poll());
                desk::refresh_fomc();
            });
        });
        // paced: a burst of fetches at startup gets every Nasdaq request stalled
        every(600.0, "52-week ranges", || {
            let syms: Vec<String> = market().uni.keys().cloned().collect();
            for s in syms {
                market::refresh_yearly(&s);
                sleep(1.0);
            }
        });
        every_ok(1800.0, "congress", filings::scan_congress);
        every_ok(6.0 * 3600.0, "insiders", filings::scan_insiders);
        every_ok(12.0 * 3600.0, "13F overlap", filings::build_overlap);
    }
    if mode != Mode::Live {
        news::seed();
        std::thread::spawn(|| {
            let mut rng = PyRandom::clock();
            loop {
                sleep(rng.uniform(25.0, 55.0));
                if rng.random() < 0.75 {
                    let item = news::make_item(&market(), &mut rng, now(), None);
                    hub::broadcast(&json!({"type": "news", "item": item}));
                }
            }
        });
        every(15.0, "calendar", release_headlines);
    }
    let tag = if mode == Mode::Live { ", REAL DATA ONLY" } else { "" };
    println!("Bloomberg Terminal clone  →  http://localhost:{port}   (data mode: {}{tag})", mode.name());
    server::serve(listener, ["127.0.0.1", "localhost", "::1"].contains(&host.as_str()));
}

/// A simulated release prints a headline and lifts simulated volatility.
fn release_headlines() {
    for ev in eco::update() {
        let mut m = market();
        m.set_burst(2.5, 240.0);
        let mut item = news::make_item(&m, &mut PyRandom::clock(), now(), Some("MACRO"));
        drop(m);
        let v = |k: &str| format!("{}{}", ev[k], gs(&ev, "unit"));
        let name = gs(&ev, "name");
        item["headline"] = json!(format!("JUST OUT: {name} {} vs {} est", v("actual"), v("survey")));
        item["body"] = json!(format!(
            "{name} printed {} versus a {} consensus (previous {}). Sim volatility is elevated for the next few minutes as desks reprice the path.\n\nThe story is developing. Refresh for updates.",
            v("actual"), v("survey"), v("previous")
        ));
        hub::broadcast(&json!({"type": "news", "item": item}));
    }
}

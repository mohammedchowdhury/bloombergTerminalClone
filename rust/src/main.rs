//! Bloomberg Terminal clone server: web client, REST API and a live event
//! stream in one binary. Env: PORT=8337 HOST=127.0.0.1

#![recursion_limit = "256"]

mod alpha;
mod bonds;
mod desk;
mod feeds;
mod filings;
mod hub;
mod live;
mod market;
mod options;
mod prefs;
mod server;
#[cfg(test)]
mod tests;
mod util;

use market::market;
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
    eprintln!("live data: first poll applied {} quotes", live::poll()); // real prices before anything is served
    hub::load_alerts();
    alpha::start_autorefresh();
    every(1.0, "tick", || {
        hub::tick();
    });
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
    println!("Bloomberg Terminal clone  →  http://localhost:{port}   (real data only)");
    server::serve(listener, ["127.0.0.1", "localhost", "::1"].contains(&host.as_str()));
}

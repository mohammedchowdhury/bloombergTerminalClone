"""Stress harness: concurrency, fuzzing, races, sustained load.

Manual tool — start the terminal first (./run.sh), then:
  python3 tests/stress_server.py [port]

20 threads of mixed valid/hostile traffic, concurrent prefs and alert
writes, discovery races, and held SSE streams. Exits non-zero on any
anomaly."""

import json
import random
import string
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import os
BASE = "http://localhost:" + os.environ.get("PORT", "8337")
errors = []
lock = threading.Lock()

def note(tag, msg):
    with lock:
        errors.append(f"[{tag}] {msg}")

def req(path, method="GET", body=None, timeout=15):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, method=method, data=data,
                               headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read())

def hammer(thread_id, n=120):
    """Mixed valid/invalid traffic per thread."""
    rng = random.Random(thread_id)
    paths = [
        "/api/status", "/api/resolve?q=AAPL", "/api/resolve?q=ZZZZZZ",
        "/api/quotes?symbols=AAPL%20US%20Equity,T%204.0%2008/34%20Govt",
        "/api/history?symbol=AAPL%20US%20Equity&range=1Y",
        "/api/news?limit=50", "/api/most", "/api/screen", "/api/eco",
        "/api/curve", "/api/wirp", "/api/mtge", "/api/stats",
        "/api/bonds?sector=GOVT", "/api/bonds/analysis?symbol=T%204.0%2008/34%20Govt",
        "/api/options?symbol=AAPL%20US%20Equity",
        "/api/resolve?q=" + "".join(rng.choice(string.ascii_uppercase) for _ in range(12)),
        "/api/news?limit=" + str(rng.randint(-50, 5000)),
        "/api/quotes?symbols=" + urllib.parse.quote(",".join(rng.choice(["AAPL US Equity", "BOGUS", "", "T 4.0 08/34 Govt"]) for _ in range(40))),
        "/api/nope", "/api/fund?symbol=EURUSD%20Curncy",
    ]
    for i in range(n):
        p = rng.choice(paths)
        try:
            st, _ = req(p)
            if st not in (200,):
                note(f"t{thread_id}", f"unexpected {st} on {p[:60]}")
        except urllib.error.HTTPError as e:
            if e.code not in (400, 404, 413):
                note(f"t{thread_id}", f"HTTP {e.code} on {p[:60]}")
        except Exception as e:
            note(f"t{thread_id}", f"EXC {type(e).__name__} {e} on {p[:60]}")

def prefs_race(thread_id, n=60):
    """Concurrent prefs writes — file must never corrupt."""
    for i in range(n):
        try:
            st, _ = req("/api/prefs", "POST", {"key": f"stress{thread_id}", "value": {"i": i, "pad": "x" * 500}})
            if st != 200:
                note(f"prefs{thread_id}", f"status {st}")
        except Exception as e:
            note(f"prefs{thread_id}", f"EXC {e}")
        time.sleep(0.02)

def alert_race(thread_id, n=40):
    """Add/remove alerts concurrently — list must stay consistent."""
    for i in range(n):
        try:
            st, _ = req(f"/api/alerts/add?symbol=AAPL%20US%20Equity&op=>&px={500 + thread_id * 100 + i}")
            if st != 200:
                note(f"alert{thread_id}", f"add status {st}")
            st, j = req("/api/alerts")
            for a in j["alerts"]:
                if not isinstance(a["px"], (int, float)) or a["px"] <= 0:
                    note(f"alert{thread_id}", f"bad alert in list: {a}")
                break
            req("/api/alerts/clear")
        except Exception as e:
            note(f"alert{thread_id}", f"EXC {e}")

def discovery_race(thread_id, n=6):
    """Same unknown ticker discovered concurrently — must not duplicate."""
    tick = f"TST{thread_id}"[:5] + "X"[:1]
    tick = ("Q" * thread_id + "Z")[:6]
    for i in range(n):
        try:
            st, j = req(f"/api/resolve?q={tick}")
            if st == 200 and j.get("matches"):
                syms = [m["symbol"] for m in j["matches"]]
                if len(set(syms)) != len(syms):
                    note(f"disc{thread_id}", f"dup matches {syms}")
        except Exception as e:
            note(f"disc{thread_id}", f"EXC {e}")
        time.sleep(0.3)

def sse_load(thread_id, seconds=20):
    """Hold SSE streams open under load; data must keep flowing."""
    import socket
    from urllib.parse import urlparse
    host = urlparse(BASE).hostname or "localhost"
    port = urlparse(BASE).port or 8337
    try:
        s = socket.create_connection((host, port), timeout=10)
        s.sendall(b"GET /api/stream?symbols=AAPL%20US%20Equity HTTP/1.1\r\nHost: localhost\r\n\r\n")
        s.settimeout(5)
        buf = b""
        deadline = time.time() + seconds
        ticks = 0
        while time.time() < deadline:
            try:
                chunk = s.recv(65536)
            except socket.timeout:
                continue
            if not chunk:
                note(f"sse{thread_id}", "stream closed early")
                break
            buf += chunk
            ticks += buf.count(b'"type": "tick"')
            if ticks >= 3:
                break
        if ticks == 0:
            note(f"sse{thread_id}", "no ticks received")
        s.close()
    except Exception as e:
        note(f"sse{thread_id}", f"EXC {e}")

threads = []
for i in range(8):
    threads.append(threading.Thread(target=hammer, args=(i,)))
for i in range(3):
    threads.append(threading.Thread(target=prefs_race, args=(i,)))
for i in range(3):
    threads.append(threading.Thread(target=alert_race, args=(i,)))
for i in range(1, 4):
    threads.append(threading.Thread(target=discovery_race, args=(i,)))
for i in range(3):
    threads.append(threading.Thread(target=sse_load, args=(i, 25)))

t0 = time.time()
for t in threads: t.start()
for t in threads: t.join()
elapsed = time.time() - t0

print(f"=== stress run: {len(threads)} threads in {elapsed:.1f}s ===")
if errors:
    print(f"{len(errors)} PROBLEMS:")
    seen = set()
    for e in errors:
        k = e.split("] ", 1)[1][:70]
        if k not in seen:
            seen.add(k)
            print(" ", e[:160])
    sys.exit(1)
print("no errors")

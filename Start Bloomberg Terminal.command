#!/bin/sh
# Double-click: start the Bloomberg Terminal server and open it in your browser.
# Safe to double-click again while it is already running — it just reopens the UI.
# (Set BLOOM_NO_OPEN=1 to start without opening the browser.)

PORT="${PORT:-8337}"
RUN_DIR="$HOME/.bloombergterminal"
LOG="$RUN_DIR/server.log"
PIDFILE="$RUN_DIR/server.pid"

REPO="$(cd "$(dirname "$0")" && pwd)"
if [ ! -f "$REPO/rust/Cargo.toml" ]; then
  # Icon was moved (e.g. to the Desktop) — fall back to BLOOM_REPO or the default install location.
  REPO="${BLOOM_REPO:-$HOME/Documents/BloombergTerminal}"
fi

mkdir -p "$RUN_DIR"

# Local secrets live outside the repo — see the comment in run.sh.
[ -f "$RUN_DIR/env" ] && . "$RUN_DIR/env"

serving() { curl -s -o /dev/null --max-time 2 "http://localhost:$PORT/"; }

open_ui() {
  if [ -d "/Applications/Google Chrome.app" ] || [ -d "$HOME/Applications/Google Chrome.app" ]; then
    open -na "Google Chrome" --args --app="http://localhost:$PORT/"
  else
    open "http://localhost:$PORT/"
  fi
}

# A server from a previous double-click? Open the UI if it answers, restart if wedged.
if [ -f "$PIDFILE" ]; then
  OLD="$(cat "$PIDFILE" 2>/dev/null)"
  # only trust the pidfile if the pid is still OUR server — a recycled pid must
  # never be signalled (Stop script does the same check before killing)
  if [ -n "$OLD" ] && kill -0 "$OLD" 2>/dev/null \
       && ps -p "$OLD" -o command= 2>/dev/null | grep -q "/bloomterm$"; then
    i=0
    while [ $i -lt 30 ]; do
      serving && break
      kill -0 "$OLD" 2>/dev/null || break
      sleep 0.5
      i=$((i+1))
    done
    if serving; then
      echo "Terminal is already running — opening it."
      [ "${BLOOM_NO_OPEN:-0}" = 1 ] || open_ui
      echo "You can close this window."
      exit 0
    fi
    echo "Previous server process (pid $OLD) never came up — restarting it."
    kill -TERM "$OLD" 2>/dev/null
    i=0
    while kill -0 "$OLD" 2>/dev/null && [ $i -lt 10 ]; do sleep 0.5; i=$((i+1)); done
    kill -0 "$OLD" 2>/dev/null && kill -KILL "$OLD" 2>/dev/null
  fi
  rm -f "$PIDFILE"
fi

# Bound the log: keep at most ~1 MB of the previous run.
if [ -f "$LOG" ] && [ "$(wc -c < "$LOG" | tr -d ' ')" -gt 5000000 ]; then
  tail -c 1000000 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
fi

cd "$REPO" || exit 1
# Build first (a no-op when nothing changed; the first time takes about a minute).
CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$HOME/.cache/bloomterm-target}"
export CARGO_TARGET_DIR
PATH="$PATH:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin"   # Finder starts with a bare PATH
command -v cargo >/dev/null || { echo "Rust is not installed: see https://rustup.rs"; exit 1; }
cargo build --release --manifest-path rust/Cargo.toml || exit 1

echo "Starting terminal on http://localhost:$PORT  (data mode: ${BLOOM_DATA:-live})"
PORT="$PORT" BLOOM_DATA="${BLOOM_DATA:-live}" nohup "$CARGO_TARGET_DIR/release/bloomterm" >>"$LOG" 2>&1 </dev/null &
echo $! > "$PIDFILE"
PID="$(cat "$PIDFILE")"

i=0
while [ $i -lt 60 ]; do          # up to 30 s — first start may warm caches
  kill -0 "$PID" 2>/dev/null || break
  serving && break
  sleep 0.5
  i=$((i+1))
done

if ! kill -0 "$PID" 2>/dev/null; then
  echo "Server process exited unexpectedly. Last log lines:"
  tail -n 15 "$LOG"
  rm -f "$PIDFILE"
  exit 1
fi

if serving; then
  echo "Terminal is up:  http://localhost:$PORT"
  echo "Log: $LOG"
  [ "${BLOOM_NO_OPEN:-0}" = 1 ] || open_ui
  echo "You can close this window. Stop the server with the Stop icon."
  exit 0
fi

echo "Server did not answer after 30 s. Last log lines:"
tail -n 15 "$LOG"
exit 1

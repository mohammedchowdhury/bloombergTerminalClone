#!/bin/sh
# Double-click: safely stop the Bloomberg Terminal server.
# Only kills a process that really is this project's server (server/app.py) —
# anything else on the port is reported and left alone.

PORT="${PORT:-8337}"
RUN_DIR="$HOME/.bloombergterminal"
PIDFILE="$RUN_DIR/server.pid"

is_ours() { ps -p "$1" -o command= 2>/dev/null | grep -q "server/app\.py"; }

stop_pid() {  # graceful SIGTERM, escalate to SIGKILL only if it won't go down
  kill -TERM "$1" 2>/dev/null
  i=0
  while kill -0 "$1" 2>/dev/null && [ $i -lt 20 ]; do sleep 0.5; i=$((i+1)); done
  if kill -0 "$1" 2>/dev/null; then
    echo "  …did not exit cleanly, forcing it down."
    kill -KILL "$1" 2>/dev/null
    sleep 1
  fi
  ! kill -0 "$1" 2>/dev/null
}

handled=0

# 1) Server started by the Start icon (tracked in the pidfile).
if [ -f "$PIDFILE" ]; then
  PID="$(cat "$PIDFILE" 2>/dev/null)"
  if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
    if is_ours "$PID"; then
      echo "Stopping terminal server (pid $PID)…"
      stop_pid "$PID" || { echo "Could not stop pid $PID."; exit 1; }
      handled=1
    else
      echo "Pidfile points at pid $PID, which is not the terminal server — ignoring it."
    fi
  fi
  rm -f "$PIDFILE"
fi

# 2) Anything else of ours still listening on the port (e.g. started via run.sh).
for PID in $(lsof -t -nP -sTCP:LISTEN -iTCP:"$PORT" 2>/dev/null); do
  if is_ours "$PID"; then
    echo "Stopping terminal server on port $PORT (pid $PID)…"
    stop_pid "$PID" || { echo "Could not stop pid $PID."; exit 1; }
    handled=1
  else
    echo "Port $PORT is held by pid $PID, which is NOT the terminal server — leaving it alone:"
    ps -p "$PID" -o command=
  fi
done

if [ "$handled" = 1 ]; then
  echo "Terminal stopped."
else
  echo "No terminal server running — nothing to stop."
fi

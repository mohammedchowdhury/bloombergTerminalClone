#!/bin/sh
# Bloomberg Terminal clone — start the server and open the terminal.
# Usage: ./run.sh [--open]   (env: PORT=8337 BLOOM_DATA=auto|live|sim)
cd "$(dirname "$0")" || exit 1

PORT="${PORT:-8337}"
BLOOM_DATA="${BLOOM_DATA:-live}"   # live = real data only; auto = +simulated scaffold; sim = offline
export PORT BLOOM_DATA

# Local secrets live outside the repo ($HOME/.bloombergterminal/env), e.g.:
#   export SEC_USER_AGENT="Your Name you@example.com"
[ -f "$HOME/.bloombergterminal/env" ] && . "$HOME/.bloombergterminal/env"

if [ "$1" = "--open" ]; then
  ( sleep 1.5; open "http://localhost:$PORT" 2>/dev/null || xdg-open "http://localhost:$PORT" 2>/dev/null ) &
fi

echo "Starting terminal on http://localhost:$PORT  (data mode: $BLOOM_DATA)"
exec python3 server/app.py

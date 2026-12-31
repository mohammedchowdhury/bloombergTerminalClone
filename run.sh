#!/bin/sh
# Bloomberg Terminal clone: build and start the server.
# Usage: ./run.sh [--open]   (env: PORT=8337)
cd "$(dirname "$0")" || exit 1

PORT="${PORT:-8337}"
# build output is large: keep it out of the project folder (and out of iCloud)
CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$HOME/.cache/bloomterm-target}"
export PORT CARGO_TARGET_DIR

[ -f "$HOME/.bloombergterminal/env" ] && . "$HOME/.bloombergterminal/env"

PATH="$PATH:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin"   # Finder starts with a bare PATH
command -v cargo >/dev/null || { echo "Rust is not installed: see https://rustup.rs"; exit 1; }
cargo build --release --manifest-path rust/Cargo.toml || exit 1

if [ "$1" = "--open" ]; then
  ( sleep 1.5; open "http://localhost:$PORT" 2>/dev/null || xdg-open "http://localhost:$PORT" 2>/dev/null ) &
fi
exec "$CARGO_TARGET_DIR/release/bloomterm"

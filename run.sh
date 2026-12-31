#!/bin/sh
# Bloomberg Terminal clone: build and start the server.
# Usage: ./run.sh [--open]   (env: PORT=8337 BLOOM_DATA=live|auto|sim)
cd "$(dirname "$0")" || exit 1

PORT="${PORT:-8337}"
BLOOM_DATA="${BLOOM_DATA:-live}"
# build output is large: keep it out of the project folder (and out of iCloud)
CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$HOME/.cache/bloomterm-target}"
export PORT BLOOM_DATA CARGO_TARGET_DIR

[ -f "$HOME/.bloombergterminal/env" ] && . "$HOME/.bloombergterminal/env"

PATH="$PATH:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin"   # Finder starts with a bare PATH
command -v cargo >/dev/null || { echo "Rust is not installed: see https://rustup.rs"; exit 1; }
cargo build --release --manifest-path rust/Cargo.toml || exit 1

if [ "$1" = "--open" ]; then
  ( sleep 1.5; open "http://localhost:$PORT" 2>/dev/null || xdg-open "http://localhost:$PORT" 2>/dev/null ) &
fi
exec "$CARGO_TARGET_DIR/release/bloomterm"

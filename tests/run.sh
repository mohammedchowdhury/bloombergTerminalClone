#!/bin/sh
# Run the whole test suite: server (cargo) + client (node).
cd "$(dirname "$0")/.." || exit 1
fail=0

echo "== server tests =="
CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$HOME/.cache/bloomterm-target}" cargo test --manifest-path rust/Cargo.toml || fail=1

echo
echo "== client tests =="
node tests/test_client.mjs || fail=1

echo
if [ "$fail" = 0 ]; then echo "ALL TESTS PASSED"; else echo "TESTS FAILED"; exit 1; fi

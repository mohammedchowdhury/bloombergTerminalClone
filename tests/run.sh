#!/bin/sh
# Run the whole test suite: server (unittest) + client (node).
cd "$(dirname "$0")/.." || exit 1
fail=0

echo "== server tests =="
python3 -m unittest discover -s tests -v || fail=1

echo
echo "== client tests =="
node tests/test_client.mjs || fail=1

echo
if [ "$fail" = 0 ]; then echo "ALL TESTS PASSED"; else echo "TESTS FAILED"; exit 1; fi

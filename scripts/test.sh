#!/usr/bin/env bash
# test.sh: all tests that need no model, in parallel (seconds). They use temporary files and never touch the running server.
cd "$(dirname "$0")/.." || exit 1
t=$(mktemp -d); rc=0
for f in tests/test_*.py; do ( timeout 120 .venv/bin/python "$f" > "$t/$(basename "$f")" 2>&1; echo $? > "$t/$(basename "$f").rc" ) & done; wait
for f in tests/test_*.py; do b=$(basename "$f"); r=$(cat "$t/$b.rc"); echo "$b: $(grep -c ^PASS "$t/$b") passed, $(grep -c ^FAIL "$t/$b") failed"; [ "$r" = 0 ] || { rc=1; grep -v ^PASS "$t/$b" | tail -25 | cut -c1-600; }; done
rm -rf "$t"; exit $rc

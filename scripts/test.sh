#!/usr/bin/env bash
# test.sh: all tests that need no model, in parallel (seconds). They use temporary files and never touch the running server.
cd "$(dirname "$0")/.." || exit 1
t=$(mktemp -d); rc=0
export t      # not more at a time than there are cores: some tests measure time
printf '%s\n' tests/test_*.py | xargs -P "${JOBS:-$(nproc)}" -I{} bash -c 'timeout 120 .venv/bin/python {} > "$t/$(basename {})" 2>&1; echo $? > "$t/$(basename {}).rc"' 
for f in tests/test_*.py; do b=$(basename "$f"); r=$(cat "$t/$b.rc"); echo "$b: $(grep -c ^PASS "$t/$b") passed, $(grep -c ^FAIL "$t/$b") failed"; [ "$r" = 0 ] || { rc=1; grep -v ^PASS "$t/$b" | tail -25 | cut -c1-600; }; done
rm -rf "$t"; exit $rc

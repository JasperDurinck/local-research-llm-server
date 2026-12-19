#!/usr/bin/env bash
# test-ui.sh [screenshot directory]: browser test of the web page against throwaway servers with the fake model, in six parts side by side.
# Needs Node >= 22 and a Chromium: set CHROMIUM, or have one from Playwright in ~/.cache/ms-playwright.
cd "$(dirname "$0")/.." || exit 1
b=${CHROMIUM:-$(ls -d "$HOME"/.cache/ms-playwright/chromium*/*/{chrome-headless-shell,chrome} 2>/dev/null | head -1)}
t=$(mktemp -d); rc=0
for p in a b c d e f; do ( timeout -k 2 110 node tests/ui.mjs "$b" "$1" $p > "$t/$p" 2>&1; echo $? > "$t/$p.rc" ) & done; wait
for p in a b c d e f; do r=$(cat "$t/$p.rc"); echo "ui $p: $(grep -c ^PASS "$t/$p") passed, $(grep -c ^FAIL "$t/$p") failed"; [ "$r" = 0 ] || { rc=1; grep -v ^PASS "$t/$p" | cut -c1-600; }; done
rm -rf "$t"; exit $rc

#!/usr/bin/env bash
# test-ui.sh [screenshot directory]: browser test of the web page against a throwaway server with the fake model.
# Needs Node >= 22 and a Chromium: set CHROMIUM, or have one from Playwright in ~/.cache/ms-playwright.
cd "$(dirname "$0")/.." || exit 1
b=${CHROMIUM:-$(ls -d "$HOME"/.cache/ms-playwright/chromium*/*/{chrome-headless-shell,chrome} 2>/dev/null | head -1)}
log=$(mktemp); timeout -k 2 115 node tests/ui.mjs "$b" "$1" > "$log" 2>&1; rc=$?
echo "ui: $(grep -c ^PASS "$log") passed, $(grep -c ^FAIL "$log") failed"; [ $rc = 0 ] || grep -v ^PASS "$log" | cut -c1-600; rm -f "$log"; exit $rc

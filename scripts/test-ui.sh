#!/usr/bin/env bash
# test-ui.sh [screenshot directory]: browser test of the web page against throwaway servers with the fake model, in eleven parts side by side.
# Needs Node >= 22 and a Chromium: set CHROMIUM, or have one from Playwright in ~/.cache/ms-playwright.
cd "$(dirname "$0")/.." || exit 1
b=${CHROMIUM:-$(ls -d "$HOME"/.cache/ms-playwright/chromium*/*/{chrome-headless-shell,chrome} 2>/dev/null | head -1)}
t=$(mktemp -d); rc=0
export b t out="$1"      # four at a time: more browsers on a small machine make the tests miss their moment
printf '%s\n' b a i j k c d e f g h | xargs -P "${UI_JOBS:-4}" -I{} bash -c 'timeout -k 2 110 node tests/ui.mjs "$b" "$out" {} > "$t/{}" 2>&1; echo $? > "$t/{}.rc"' 
for p in a b c d e f g h i j k; do r=$(cat "$t/$p.rc"); echo "ui $p: $(grep -c ^PASS "$t/$p") passed, $(grep -c ^FAIL "$t/$p") failed"; [ "$r" = 0 ] || { rc=1; grep -v ^PASS "$t/$p" | cut -c1-600; }; done
rm -rf "$t"; exit $rc

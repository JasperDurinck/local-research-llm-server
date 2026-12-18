#!/usr/bin/env bash
# build.sh: make docs/slides.pdf from slides/*.html, in the order of deck.json. Needs a Chromium (CHROMIUM, or Playwright's); loads two fonts from Google Fonts.
set -euo pipefail
cd "$(dirname "$0")"
b=${CHROMIUM:-$(ls -d "$HOME"/.cache/ms-playwright/chromium*/*/{chrome-headless-shell,chrome} 2>/dev/null | head -1)}
t=$(mktemp -d); trap 'rm -rf "$t"' EXIT
python3 - > "$t/deck.html" <<'P'
import json
d = json.load(open("deck.json"))
print("<!DOCTYPE html><html lang=en><meta charset=utf-8><title>" + d["title"] + "</title>")
for f in d["faces"].values(): print(f'<link rel=stylesheet href="{f["href"]}">')
print("<style>@page{size:1920px 1080px;margin:0}body{margin:0}section{position:relative;width:1920px;height:1080px;overflow:hidden;break-after:page;print-color-adjust:exact;-webkit-print-color-adjust:exact}section:last-child{break-after:auto}aside{display:none}" + open("deck.css").read() + "</style>")
for s in d["order"]: print(open(f"slides/{s}.html").read())
P
"$b" --headless --no-sandbox --disable-gpu --no-pdf-header-footer --virtual-time-budget=15000 --print-to-pdf="$t/slides.pdf" "file://$t/deck.html" 2>/dev/null
mv "$t/slides.pdf" ../slides.pdf; ls -lh ../slides.pdf

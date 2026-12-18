#!/usr/bin/env bash
# install.sh [manifest.toml]: set everything up in this directory. Safe to run again: it only does what is missing.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || { echo "Python 3.11 or newer is needed"; exit 1; }
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/python -m pip install -q -r requirements.txt
[ -f .env ] || { umask 077; cp .env.example .env; umask 022; }
key="$HOME/.config/local-llm/key"
if [ -z "$(sed -n 's/^LLM_MASTER_KEY=//p' .env)" ] && [ ! -s "$key" ]; then
  mkdir -p -m 700 "$(dirname "$key")"; (umask 077; .venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(32))' > "$key")
fi
[ -x bin/llama-server ] || scripts/build.sh cpu
[ -z "${1:-}" ] || scripts/manifest.sh apply "$1" --download
echo "Ready. Start it with: scripts/gateway.sh start"
echo "Master key, needed once to create the admin account: LLM_MASTER_KEY in .env, or else $key"

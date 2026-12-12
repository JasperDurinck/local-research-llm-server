#!/usr/bin/env bash
# load.sh [name]: ask the gateway to load a model now (default: MODEL in config.env). Waits until it is ready.
set -euo pipefail
. "$(dirname "$0")/common.sh"
body='{}'; [ -n "${1:-}" ] && body="{\"model\": \"$1\"}"
for i in $(seq 1 20); do curl -fsS -o /dev/null "http://$HOST:$GATEWAY_PORT/healthz" 2>/dev/null && break; sleep 0.5; done
curl -sS -X POST "http://$HOST:$GATEWAY_PORT/admin/load" -H "Authorization: Bearer $(cat "$KEYFILE")" -d "$body"; echo

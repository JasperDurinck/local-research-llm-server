#!/usr/bin/env bash
# keepalive.sh <minutes>: keep the model loaded for that long once it is loaded. -1 = until changed, 0 = normal idle rule.
set -euo pipefail
. "$(dirname "$0")/common.sh"
curl -sS -X POST "http://$HOST:$GATEWAY_PORT/admin/keepalive" -H "Authorization: Bearer $(cat "$KEYFILE")" -d "{\"minutes\": ${1:?usage: keepalive.sh <minutes>}}"; echo

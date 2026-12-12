#!/usr/bin/env bash
# unload.sh: ask the gateway to unload the model now (refused while requests are in flight; stop.sh forces it).
set -euo pipefail
. "$(dirname "$0")/common.sh"
curl -sS -X POST "http://$HOST:$GATEWAY_PORT/admin/unload" -H "Authorization: Bearer $(cat "$KEYFILE")"; echo

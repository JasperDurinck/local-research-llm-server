#!/usr/bin/env bash
# serve.sh [name] [--load]: make the service available. Starts the gateway (detached) if it is not running and,
# with a name, makes that model the default. The model itself is loaded on demand by the first request and
# unloaded after IDLE_UNLOAD_MIN minutes without requests (config.env). --load loads it right away.
set -euo pipefail
. "$(dirname "$0")/common.sh"
name=""; load=0
for a in "$@"; do case "$a" in --load) load=1;; *) name="$a";; esac; done
if [ -n "$name" ]; then
  file=$(toml "$name" file)
  [ -f "$ROOT/models/$file" ] || { echo "missing models/$file: run scripts/fetch.sh $name"; exit 1; }
  python3 "$ROOT/gateway/config.py" set MODEL "$name"
fi
"$ROOT/scripts/gateway.sh" start
. "$ROOT/scripts/common.sh"
echo "default model: $MODEL (loads on the first request; idle unload after $IDLE_UNLOAD_MIN min)"
echo "API + web UI: http://$HOST:$GATEWAY_PORT"
if [ "$load" = 1 ]; then exec "$ROOT/scripts/load.sh" ${name:+"$name"}; fi

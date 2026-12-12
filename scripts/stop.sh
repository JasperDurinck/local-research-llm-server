#!/usr/bin/env bash
# stop.sh [all]: unload the model now (stop llama-server, frees its RAM). "all" also stops the gateway.
# The gateway stays up and reloads the model on the next request.
# Only ever signals the pids recorded in run/.
set -uo pipefail
. "$(dirname "$0")/common.sh"
pidf="$ROOT/run/server.pid"
if [ -f "$pidf" ] && kill -0 "$(cat "$pidf")" 2>/dev/null && grep -q llama-server "/proc/$(cat "$pidf")/cmdline" 2>/dev/null; then
  pid=$(cat "$pidf"); kill "$pid"
  for i in $(seq 1 30); do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
  kill -0 "$pid" 2>/dev/null && kill -9 "$pid"
  echo "llama-server stopped"
else echo "llama-server not running"; fi
rm -f "$pidf" "$ROOT/run/server.model"
[ "${1:-}" = all ] && "$ROOT/scripts/gateway.sh" stop
exit 0

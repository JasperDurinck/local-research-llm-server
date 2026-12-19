#!/usr/bin/env bash
# stop.sh [name|all]: unload now (stop llama-server, frees its RAM), even mid-request.
#   no argument: every loaded model; <name>: that model only; all: every model and the gateway.
# The gateway stays up and reloads a model on the next request that needs it.
# Only ever signals the pids recorded in run/models/.
set -uo pipefail
. "$(dirname "$0")/common.sh"
stop_one() {
  local n=$1 pid; pid=$(pid_of "$n")
  if [ -n "$pid" ]; then
    kill -CONT "$pid" 2>/dev/null; kill "$pid"      # a paused model must run to be able to stop
    for i in $(seq 1 30); do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
    kill -0 "$pid" 2>/dev/null && kill -9 "$pid"
    echo "llama-server $n stopped"
  fi
  rm -f "$RUNM/$n.pid" "$RUNM/$n.port" "$RUNM/$n.slots" "$RUNM/$n.group" "$RUNM/$n.cores" "$RUNM/$n.cards"
}
case "${1:-}" in
  ""|all) n=0
          for f in "$RUNM"/*.pid; do [ -f "$f" ] || continue; stop_one "$(basename "$f" .pid)"; n=$((n+1)); done
          [ $n = 0 ] && echo "no model loaded"
          rm -f "$ROOT/run/server.pid" "$ROOT/run/server.model"   # layout before multi-model
          if [ "${1:-}" = all ]; then "$ROOT/scripts/gateway.sh" stop; [ ! -d "$ROOT/data/postgres" ] || "$ROOT/scripts/db.sh" stop; fi;;
  *) stop_one "$1";;
esac
exit 0

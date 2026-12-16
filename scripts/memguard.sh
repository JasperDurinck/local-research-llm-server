#!/usr/bin/env bash
# memguard.sh <cap_gb> <log>: hard cap on the TOTAL resident memory (VmRSS, incl. mapped model pages) of all
# llama-servers in run/models/. Checked every second; above the cap the most recently started server is killed
# at once and the reason logged. One instance at a time (flock); backend.sh starts it with every model and it
# exits once no model has been loaded for 5 s.
. "$(dirname "$0")/common.sh"
cap_kb=$(( $1 * 1024 * 1024 )); log=$2
mkdir -p "$ROOT/run"
exec 9>"$ROOT/run/memguard.lock"; flock -n 9 || exit 0
empty=0
while [ $empty -lt 5 ]; do
  total=0; newest=; newest_t=0; names=
  for f in "$RUNM"/*.pid; do
    [ -f "$f" ] || continue
    pid=$(cat "$f"); kill -0 "$pid" 2>/dev/null || continue
    rss=$(awk '/^VmRSS/ {print $2}' "/proc/$pid/status" 2>/dev/null); total=$((total + ${rss:-0}))
    t=$(awk '{print $22}' "/proc/$pid/stat" 2>/dev/null)
    if [ "${t:-0}" -ge "$newest_t" ]; then newest_t=${t:-0}; newest=$pid; newest_name=$(basename "$f" .pid); fi
    names="$names $(basename "$f" .pid)"
  done
  if [ -z "$names" ]; then empty=$((empty+1)); else empty=0; fi
  if [ "$total" -gt "$cap_kb" ]; then
    kill -9 "$newest"
    echo "$(date '+%F %T') memguard: killed llama-server $newest_name (pid $newest); total RSS of [$names ] $((total/1024)) MB > cap $1 GB" | tee -a "$log"
  fi
  sleep 1
done

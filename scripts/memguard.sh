#!/usr/bin/env bash
# memguard.sh <pid> <cap_gb> <log>: hard memory cap for llama-server. Checks the process's resident memory
# (VmRSS, incl. mapped model pages) every second; above the cap it kills the server at once and logs why.
# Started by backend.sh next to every server; exits when the server exits.
pid=$1; cap_kb=$(( $2 * 1024 * 1024 )); log=$3
while kill -0 "$pid" 2>/dev/null; do
  rss=$(awk '/^VmRSS/ {print $2}' "/proc/$pid/status" 2>/dev/null)
  if [ -n "$rss" ] && [ "$rss" -gt "$cap_kb" ]; then
    kill -9 "$pid"
    echo "$(date '+%F %T') memguard: killed llama-server pid $pid, RSS $((rss/1024)) MB > cap $2 GB" | tee -a "$log"
    exit 0
  fi
  sleep 1
done

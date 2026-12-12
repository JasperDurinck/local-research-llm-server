#!/usr/bin/env bash
# status.sh: what is up, on which cores, resident memory, and speed of the last requests.
set -uo pipefail
. "$(dirname "$0")/common.sh"
. "$ROOT/config.env"
rss() { awk '/VmRSS/ {printf "%.2f GB", $2/1048576}' "/proc/$1/status" 2>/dev/null; }
sp=$(cat "$ROOT/run/server.pid" 2>/dev/null); gp=$(cat "$ROOT/run/gateway.pid" 2>/dev/null)
if [ -n "$sp" ] && kill -0 "$sp" 2>/dev/null; then
  echo "llama-server: up  pid $sp  model $MODEL  mode $MODE  cores $(taskset -cp "$sp" | sed 's/.*: //')  threads $THREADS  slots $PARALLEL  RSS $(rss "$sp")"
else echo "llama-server: down"; fi
if [ -n "$gp" ] && kill -0 "$gp" 2>/dev/null; then echo "gateway:      up  pid $gp  http://$HOST:$GATEWAY_PORT  RSS $(rss "$gp")"; else echo "gateway:      down"; fi
echo "disk:         $(du -sh "$ROOT" | cut -f1) used by $ROOT (cap 50G)"
curl -fsS -H "Authorization: Bearer $(cat "$KEYFILE")" "http://$HOST:$GATEWAY_PORT/stats?seconds=1" 2>/dev/null | python3 -c '
import sys, json
try: d = json.load(sys.stdin)
except Exception: sys.exit()
a, b = d["avg_last20"], d["backend"]
print("backend:      up=%s processing=%s queued=%s slots=%s" % (b["up"], b["processing"], b["deferred"], b["slots_total"]))
print("last 20 ok:   decode %s tok/s, prefill %s tok/s, TTFT %s s" % (a["decode_tps"], a["prefill_tps"], a["ttft_s"]))
for r in d["requests"][:5]:
    print("  #%(id)s %(status)s in=%(prompt_tokens)s out=%(completion_tokens)s decode=%(decode_tps)s tok/s ttft=%(ttft_s)s s total=%(total_s)s s" % r)
'

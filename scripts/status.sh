#!/usr/bin/env bash
# status.sh: what is up, on which cores, resident memory, and speed of the last requests.
set -uo pipefail
. "$(dirname "$0")/common.sh"
rss() { awk '/VmRSS/ {printf "%.2f GB", $2/1048576}' "/proc/$1/status" 2>/dev/null; }
gp=$(cat "$ROOT/run/gateway.pid" 2>/dev/null); n=0
for f in "$RUNM"/*.pid; do [ -f "$f" ] || continue; name=$(basename "$f" .pid); sp=$(pid_of "$name"); [ -n "$sp" ] || continue
  echo "llama-server: up  $name  pid $sp  port $(cat "$RUNM/$name.port")  cores $(taskset -cp "$sp" | sed 's/.*: //')  threads $THREADS  RSS $(rss "$sp")"; n=$((n+1))
done
[ $n = 0 ] && echo "llama-server: off (no model loaded; default $MODEL loads on the first request)"
if [ -n "$gp" ] && kill -0 "$gp" 2>/dev/null; then echo "gateway:      up  pid $gp  http://$HOST:$GATEWAY_PORT  RSS $(rss "$gp")"; else echo "gateway:      down"; fi
echo "disk:         $(du -sh "$ROOT" | cut -f1) used by $ROOT (models: at most $MODELS_DISK_GB GB)"
curl -fsS -H "Authorization: Bearer $(master_key)" "http://$HOST:$GATEWAY_PORT/stats?seconds=1" 2>/dev/null | python3 -c '
import sys, json
try: d = json.load(sys.stdin)
except Exception: sys.exit()
a, b, s = d["avg_last20"], d["backend"], d["state"]
ka = s["keep_alive"]
keep = {"off": "off", "until_changed": "until changed", "timed": "%.0f min left" % ((ka["remaining_s"] or 0) / 60)}[ka["mode"]]
unl = "-" if s["unload_in_s"] is None else "%.0f s" % s["unload_in_s"]
print("on-demand:    state=%s latest=%s idle-unload=%g min unload-in=%s keep-alive=%s loads=%s unloads=%s" % (
    s["state"], s["model"], s["idle_unload_min"], unl, keep, s["starts"], s["unloads"]))
print("requests:     in flight=%s processing=%s queued=%s slots=%s" % (s["inflight"], b["processing"], b["deferred"], b["slots_total"]))
print("last 20 ok:   decode %s tok/s, prefill %s tok/s, TTFT %s s" % (a["decode_tps"], a["prefill_tps"], a["ttft_s"]))
for m in s.get("loaded", []):
    u = "-" if m["unload_in_s"] is None else "%.0f s" % m["unload_in_s"]
    print("  %-22s %-8s %.1f GB  in flight %s  unload-in %s  keep-alive %s" % (m["model"], m["state"], m["rss_gb"], m["inflight"], u, m["keep_alive"]["mode"]))
for r in d["requests"][:5]:
    print("  #%(id)s %(status)s in=%(prompt_tokens)s out=%(completion_tokens)s decode=%(decode_tps)s tok/s ttft=%(ttft_s)s s total=%(total_s)s s" % r)
' || true

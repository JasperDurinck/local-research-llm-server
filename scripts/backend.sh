#!/usr/bin/env bash
# backend.sh [name]: start llama-server now (detached, pinned, 127.0.0.1 only, API key) and wait for /health.
# Internal: the gateway calls this when a request needs a model. Use serve.sh / load.sh instead.
# Replaces a running server. Without a name, loads MODEL (the default) from config.env.
set -euo pipefail
. "$(dirname "$0")/common.sh"
. "$ROOT/config.env"
MEM_CAP_GB=${MEM_CAP_GB:-20}
name="${1:-$MODEL}"
file=$(toml "$name" file); gguf="$ROOT/models/$file"
[ -f "$gguf" ] || { echo "missing $gguf: run scripts/fetch.sh $name"; exit 1; }
[ -f "$KEYFILE" ] || { echo "missing API key $KEYFILE"; exit 1; }
# per-model overrides from models.toml (parallel, ctx_per_slot, extra_args); config.env gives the defaults
v=$(toml "$name" parallel);     [ -n "$v" ] && PARALLEL=$v
v=$(toml "$name" ctx_per_slot); [ -n "$v" ] && CTX_PER_SLOT=$v
MODEL_ARGS=$(toml "$name" extra_args)
mkdir -p "$ROOT/logs" "$ROOT/run"

"$ROOT/scripts/stop.sh" >/dev/null 2>&1 || true

# RAM check, after the old server is gone: file size + 2 GB margin (KV cache, buffers) must be available now
# (other projects use RAM too), and the server must fit under MEM_CAP_GB (config.env; memguard.sh enforces it live).
need_kb=$(( $(stat -c %s "$gguf") / 1024 + 2*1024*1024 ))
avail_kb=$(awk '/MemAvailable/ {print $2}' /proc/meminfo)
if [ "$need_kb" -gt $((MEM_CAP_GB*1024*1024)) ]; then
  echo "refused: $name needs ~$((need_kb/1024)) MB, above the ${MEM_CAP_GB} GB cap (MEM_CAP_GB)"; exit 1
fi
if [ "$need_kb" -gt "$avail_kb" ]; then
  echo "refused: not enough free RAM for $name: needs ~$((need_kb/1024)) MB, only $((avail_kb/1024)) MB available (other projects are using the rest). Free memory or use a smaller model."; exit 1
fi
if ss -ltn | awk '{print $4}' | grep -q ":$BACKEND_PORT\$"; then echo "port $BACKEND_PORT is in use"; exit 1; fi

log="$ROOT/logs/$name.log"
# shellcheck disable=SC2086
setsid nohup taskset -c "$CORES" "$BIN/llama-server" \
  -m "$gguf" --alias "$name" \
  --host "$HOST" --port "$BACKEND_PORT" --api-key-file "$KEYFILE" \
  -t "$THREADS" -tb "$THREADS" \
  --parallel "$PARALLEL" -c $((PARALLEL * CTX_PER_SLOT)) \
  --jinja --metrics --no-webui \
  $EXTRA_ARGS $MODEL_ARGS > "$log" 2>&1 < /dev/null &
echo $! > "$ROOT/run/server.pid"
setsid nohup "$ROOT/scripts/memguard.sh" "$(cat "$ROOT/run/server.pid")" "$MEM_CAP_GB" "$ROOT/logs/memguard.log" \
  >/dev/null 2>&1 < /dev/null &
echo "$name" > "$ROOT/run/server.model"

LOAD_TIMEOUT_S=${LOAD_TIMEOUT_S:-360}
for i in $(seq 1 "$LOAD_TIMEOUT_S"); do
  if curl -fsS -o /dev/null "http://$HOST:$BACKEND_PORT/health" 2>/dev/null; then
    echo "loaded $name on cores $CORES ($THREADS threads, $PARALLEL slots x $CTX_PER_SLOT ctx); log: $log"; exit 0
  fi
  kill -0 "$(cat "$ROOT/run/server.pid")" 2>/dev/null || { echo "llama-server exited; see $log"; tail -5 "$log"; exit 1; }
  sleep 1
done
echo "llama-server not healthy after $LOAD_TIMEOUT_S s; stopping it; see $log"
"$ROOT/scripts/stop.sh" >/dev/null 2>&1; exit 1

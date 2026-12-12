#!/usr/bin/env bash
# backend.sh [name]: start llama-server now (detached, pinned, 127.0.0.1 only, API key) and wait for /health.
# Internal: the gateway calls this when a request needs a model. Use serve.sh / load.sh instead.
# Replaces a running server. Without a name, loads MODEL (the default) from config.env.
set -euo pipefail
. "$(dirname "$0")/common.sh"
. "$ROOT/config.env"
name="${1:-$MODEL}"
file=$(toml "$name" file); gguf="$ROOT/models/$file"
[ -f "$gguf" ] || { echo "missing $gguf: run scripts/fetch.sh $name"; exit 1; }
[ -f "$KEYFILE" ] || { echo "missing API key $KEYFILE"; exit 1; }
mkdir -p "$ROOT/logs" "$ROOT/run"

"$ROOT/scripts/stop.sh" >/dev/null 2>&1 || true

# RAM check: file size + 2 GB margin (KV cache, buffers) must be available, and the stack must stay <= 16 GB.
need_kb=$(( $(stat -c %s "$gguf") / 1024 + 2*1024*1024 ))
avail_kb=$(awk '/MemAvailable/ {print $2}' /proc/meminfo)
if [ "$need_kb" -gt "$avail_kb" ] || [ "$need_kb" -gt $((16*1024*1024)) ]; then
  echo "not enough RAM: need ~$((need_kb/1024)) MB, available $((avail_kb/1024)) MB (cap 16384 MB)"; exit 1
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
  $EXTRA_ARGS > "$log" 2>&1 < /dev/null &
echo $! > "$ROOT/run/server.pid"
echo "$name" > "$ROOT/run/server.model"

for i in $(seq 1 120); do
  if curl -fsS -o /dev/null "http://$HOST:$BACKEND_PORT/health" 2>/dev/null; then
    echo "loaded $name on cores $CORES ($THREADS threads, $PARALLEL slots x $CTX_PER_SLOT ctx); log: $log"; exit 0
  fi
  kill -0 "$(cat "$ROOT/run/server.pid")" 2>/dev/null || { echo "llama-server exited; see $log"; tail -5 "$log"; exit 1; }
  sleep 1
done
echo "llama-server not healthy after 120 s; see $log"; exit 1

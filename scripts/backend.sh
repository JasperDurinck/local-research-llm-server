#!/usr/bin/env bash
# backend.sh [name]: start llama-server now (detached, pinned, 127.0.0.1 only, API key) and wait for /health.
# Internal: the gateway calls this when a request needs a model (and first unloads others if RAM is short).
# Use serve.sh / load.sh instead. Other loaded models keep running; the same model is restarted.
# Without a name, loads MODEL (the default) from config.env. The first free port from BACKEND_PORT is used and recorded in run/models/.
set -euo pipefail
. "$(dirname "$0")/common.sh"
MEM_CAP_GB=${MEM_CAP_GB:-20}
inst="${1:-$MODEL}"; name="${inst%%@*}"     # inst: name of the copy, MODEL or MODEL@2, MODEL@3, ...
CORES="${LLM_CORES:-$CORES}"               # the gateway gives each copy its own cores
file=$(toml "$name" file); gguf="$ROOT/models/$file"
[ -f "$gguf" ] || { echo "missing $gguf: run scripts/fetch.sh $name"; exit 1; }
[ -s "$BKEYFILE" ] || { echo "missing $BKEYFILE: start the gateway first"; exit 1; }
# per-model overrides from models.toml (parallel, ctx_per_slot, extra_args); config.env gives the defaults
v=$(toml "$name" parallel);     [ -n "$v" ] && PARALLEL=$v
v=$(toml "$name" ctx_per_slot); [ -n "$v" ] && CTX_PER_SLOT=$v
MODEL_ARGS=$(toml "$name" extra_args)
v=$(toml "$name" device); [ -n "$v" ] && DEVICE=$v
v=$(toml "$name" chat_template); [ -n "$v" ] && MODEL_ARGS="$MODEL_ARGS --chat-template-file $ROOT/$v"
mm="$ROOT/models/mmproj-$name.gguf"; mm_kb=0    # companion file for pictures or sound; without it the model still does text
if [ -n "$(toml "$name" mmproj)" ] && [ -f "$mm" ]; then MODEL_ARGS="$MODEL_ARGS --mmproj $mm"; mm_kb=$(( $(stat -c %s "$mm") / 1024 )); fi
mkdir -p "$ROOT/logs" "$RUNM"

"$ROOT/scripts/stop.sh" "$inst" >/dev/null 2>&1 || true
port=$(python3 "$ROOT/gateway/config.py" port)

# RAM check: file size + 2 GB margin (KV cache, buffers) must be available now (other projects use RAM too),
# and together with the models already loaded it must fit under MEM_CAP_GB (config.env; memguard.sh enforces
# the total live). The gateway unloads idle models first when they are in the way.
need_kb=${LLM_NEED_KB:-$(( $(stat -c %s "$gguf") / 1024 + mm_kb + 2*1024*1024 ))}   # the gateway passes the measured need
avail_kb=$(awk '/MemAvailable/ {print $2}' /proc/meminfo)
used_kb=0
for f in "$RUNM"/*.pid; do [ -f "$f" ] || continue; p=$(pid_of "$(basename "$f" .pid)"); [ -n "$p" ] || continue
  used_kb=$(( used_kb + $(awk '/^VmRSS/ {print $2}' "/proc/$p/status" 2>/dev/null || echo 0) )); done
if [ $((need_kb + used_kb)) -gt $((MEM_CAP_GB*1024*1024)) ]; then
  echo "refused: $name needs ~$((need_kb/1024)) MB and loaded models use $((used_kb/1024)) MB: above the ${MEM_CAP_GB} GB cap (MEM_CAP_GB). Unload a model first."; exit 1
fi
if [ "$need_kb" -gt "$avail_kb" ]; then
  echo "refused: not enough free RAM for $name: needs ~$((need_kb/1024)) MB, only $((avail_kb/1024)) MB available (other projects are using the rest). Free memory or use a smaller model."; exit 1
fi

# the only place where cpu and gpu differ: which binary, and where the weights go
case "$DEVICE" in
  gpu) server="$BIN/llama-server-gpu"; DEV_ARGS="-ngl $GPU_LAYERS"
       [ -x "$server" ] || { echo "no GPU build: run scripts/build.sh gpu"; exit 1; }
       [ -z "${LLM_CARDS:-}" ] || export CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES="$LLM_CARDS"      # the numbers of nvidia-smi
       free_mb=$(nvidia-smi ${LLM_CARDS:+-i "$LLM_CARDS"} --query-gpu=memory.free --format=csv,noheader,nounits 2>/dev/null | awk '{s+=$1} END {if (NR) print s}')      # of its cards together: llama.cpp divides the layers
       if [ "$GPU_LAYERS" -ge 99 ] && [ -n "$free_mb" ] && [ $((need_kb/1024)) -gt "$free_mb" ]; then
         echo "refused: $name needs ~$((need_kb/1024)) MB of GPU memory, $free_mb MB is free"; exit 1; fi;;
  *)   server="$BIN/llama-server"; DEV_ARGS="";;
esac

log="$ROOT/logs/$inst.log"
prio=(); [ "${BACKGROUND_NOW:-0}" = 1 ] && prio=(chrt -i 0)
# shellcheck disable=SC2086
setsid nohup "${prio[@]}" nice -n "${NICE:-0}" taskset -c "$CORES" "$server" \
  -m "$gguf" --alias "$name" \
  --host 127.0.0.1 --port "$port" --api-key-file "$BKEYFILE" \
  -t "$THREADS" -tb "$THREADS" \
  --parallel "$PARALLEL" -b "${BATCH:-512}" -ub "${BATCH:-512}" -c $((PARALLEL * CTX_PER_SLOT)) \
  --jinja --metrics --no-webui \
  --cache-ram "${CACHE_RAM_MB:-1024}" $DEV_ARGS $EXTRA_ARGS $MODEL_ARGS > "$log" 2>&1 < /dev/null &
pid=$!
echo "$pid" > "$RUNM/$inst.pid"; echo "$port" > "$RUNM/$inst.port"; echo "$PARALLEL" > "$RUNM/$inst.slots"; echo "$CORES" > "$RUNM/$inst.cores"; rm -f "$RUNM/$inst.cards"; [ -z "${LLM_CARDS:-}" ] || echo "$LLM_CARDS" > "$RUNM/$inst.cards"
setsid nohup "$ROOT/scripts/memguard.sh" "$MEM_CAP_GB" "$ROOT/logs/memguard.log" >/dev/null 2>&1 < /dev/null &

LOAD_TIMEOUT_S=${LOAD_TIMEOUT_S:-360}
for i in $(seq 1 "$LOAD_TIMEOUT_S"); do
  if curl -fsS -o /dev/null "http://127.0.0.1:$port/health" 2>/dev/null; then
    echo "loaded $name on port $port, cores $CORES ($THREADS threads, $PARALLEL slots x $CTX_PER_SLOT ctx); log: $log"; exit 0
  fi
  kill -0 "$pid" 2>/dev/null || { echo "llama-server exited; see $log"; tail -5 "$log"; exit 1; }
  sleep 1
done
echo "llama-server not healthy after $LOAD_TIMEOUT_S s; stopping it; see $log"
"$ROOT/scripts/stop.sh" "$inst" >/dev/null 2>&1; exit 1

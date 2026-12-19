#!/usr/bin/env bash
# gateway.sh start|stop|restart: the auth/metrics/web-UI gateway on 127.0.0.1:8080.
set -euo pipefail
. "$(dirname "$0")/common.sh"
pidf="$ROOT/run/gateway.pid"
running() { [ -f "$pidf" ] && kill -0 "$(cat "$pidf")" 2>/dev/null; }
start() {
  running && { echo "gateway already running (pid $(cat "$pidf"))"; return; }
  if ss -ltn | awk '{print $4}' | grep -q ":$GATEWAY_PORT\$"; then echo "port $GATEWAY_PORT is in use"; exit 1; fi
  mkdir -p "$ROOT/logs" "$ROOT/run"
  [ ! -d "$ROOT/data/postgres" ] || "$ROOT/scripts/db.sh" start      # its own database, if it has one
  cd "$ROOT/gateway"
  setsid nohup "$PY" -m uvicorn app:app --host "$HOST" --port "$GATEWAY_PORT" \
    --no-access-log --timeout-keep-alive 75 --timeout-graceful-shutdown 3 > "$ROOT/logs/gateway.log" 2>&1 < /dev/null &
  echo $! > "$pidf"; echo "gateway started (pid $!) on http://$HOST:$GATEWAY_PORT"
}
# uvicorn's graceful shutdown waits for open streams; a stream whose client vanished behind a proxy would keep the
# old process (and its llama-server generation) alive, so force it after 5 s. Closing its sockets stops the generation.
stop() {
  running || { rm -f "$pidf"; return 0; }
  local p; p=$(cat "$pidf"); kill "$p"
  for _ in $(seq 50); do kill -0 "$p" 2>/dev/null || break; sleep 0.1; done
  kill -0 "$p" 2>/dev/null && { kill -9 "$p"; echo "gateway force-stopped (open streams were cut)"; } || echo "gateway stopped"
  rm -f "$pidf"; }
case "${1:-start}" in start) start;; stop) stop;; restart) stop; sleep 1; start;; running) running;; *) echo "usage: gateway.sh start|stop|restart|running"; exit 1;; esac

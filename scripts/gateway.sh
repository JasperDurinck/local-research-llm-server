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
  cd "$ROOT/gateway"
  LLM_BACKEND="http://$HOST:$BACKEND_PORT" setsid nohup "$PY" -m uvicorn app:app --host "$HOST" --port "$GATEWAY_PORT" \
    --no-access-log --timeout-keep-alive 75 > "$ROOT/logs/gateway.log" 2>&1 < /dev/null &
  echo $! > "$pidf"; echo "gateway started (pid $!) on http://$HOST:$GATEWAY_PORT"
}
stop() { running && kill "$(cat "$pidf")" && echo "gateway stopped"; rm -f "$pidf"; }
case "${1:-start}" in start) start;; stop) stop;; restart) stop; sleep 1; start;; *) echo "usage: gateway.sh start|stop|restart"; exit 1;; esac

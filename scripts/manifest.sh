#!/usr/bin/env bash
# manifest.sh export | check FILE | apply FILE [--download]: the whole setup as one file (gateway/manifest.py).
. "$(dirname "$0")/common.sh"
exec "$PY" "$ROOT/gateway/manifest.py" "$@"

# Shared settings. Source this; do not execute.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BKEYFILE="$ROOT/run/backend.key"   # between the gateway and the model servers only; created when needed
master_key() { python3 "$ROOT/gateway/config.py" master-key; }
BIN="$ROOT/bin"
PY="$ROOT/.venv/bin/python"
# effective settings: config.env + data/config.json (gateway/config.py)
eval "$(python3 "$ROOT/gateway/config.py" env)"
# toml <name> <field>: one field of a model's effective entry
toml() { python3 "$ROOT/gateway/config.py" model "$1" "$2"; }
RUNM="$ROOT/run/models"   # one <name>.pid and <name>.port per loaded model
# llama-server pid of a loaded model, or nothing
pid_of() { local p; p=$(cat "$RUNM/$1.pid" 2>/dev/null) || return 0
  kill -0 "$p" 2>/dev/null && grep -q llama-server "/proc/$p/cmdline" 2>/dev/null && echo "$p"; return 0; }

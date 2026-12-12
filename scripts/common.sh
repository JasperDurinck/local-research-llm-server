# Shared settings. Source this; do not execute.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
KEYFILE="$HOME/.config/local-llm/key"
BIN="$ROOT/bin"
HOST=127.0.0.1          # never 0.0.0.0
GATEWAY_PORT=8080       # public (via SSH tunnel): API + web UI
BACKEND_PORT=8081       # llama-server, only the gateway talks to it
PY="$ROOT/.venv/bin/python"
# toml <name> <field>
toml() { python3 - "$ROOT/models.toml" "$1" "$2" <<'PY'
import sys, tomllib
d = tomllib.load(open(sys.argv[1], "rb"))
if sys.argv[2] not in d: sys.exit(f"unknown model {sys.argv[2]}; known: {', '.join(d)}")
print(d[sys.argv[2]].get(sys.argv[3], ""))
PY
}

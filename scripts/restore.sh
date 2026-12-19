#!/usr/bin/env bash
# restore.sh                    list the backups
# restore.sh --test [backup]    put a backup (the newest) together in a temporary folder and check it; changes nothing
# restore.sh <backup>           put it back: accounts, chats, files, agents and settings as they were then. Stops the server, keeps a backup of now.
# Not in a backup, so copy them yourself to another machine: .env, the key files in ~/.config/local-llm, and the models.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077; dir=data/backups
name() { local n; n=$(basename "${1:-}"); n=${n%.db}; [ -n "$n" ] || n=$({ ls -1 $dir/*.db 2>/dev/null || true; } | sort | tail -1 | xargs -r basename -s .db); [ -f "$dir/$n.db" ] || { echo "no backup ${n:-at all} in $dir" >&2; exit 1; }; echo "$n"; }
check() {   # folder with accounts.db: whole, readable, and what is in it
  python3 - "$1" <<'PY'
import json, pathlib, sqlite3, sys
d = pathlib.Path(sys.argv[1]); c = sqlite3.connect(f"file:{d / 'accounts.db'}?mode=ro", uri=True)
try:
    if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok": sys.exit("the database is damaged")
    have = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if lost := {"accounts", "items", "keys", "settings"} - have: sys.exit(f"not a backup of this server: {', '.join(sorted(lost))} missing")
    n = lambda t, w="": c.execute(f"SELECT COUNT(*) FROM {t} {w}").fetchone()[0] if t in have else 0
    for _, v in c.execute("SELECT k, v FROM settings"): json.loads(v)
    print(f"{n('accounts')} accounts, {n('items', 'WHERE kind=' + chr(39) + 'webchat' + chr(39))} chats, {n('agents')} agents, {n('projects')} projects, {n('attachments')} files")
except sqlite3.DatabaseError as e: sys.exit(f"the database cannot be read: {e}")
if (d / "config.json").exists(): json.loads((d / "config.json").read_text())
PY
}
collect() {   # backup, empty folder
  cp "$dir/$1.db" "$2/accounts.db"
  [ ! -f "$dir/$1.config.json" ] || cp "$dir/$1.config.json" "$2/config.json"
  [ ! -f "$dir/$1.tasks.tar.gz" ] || tar xzf "$dir/$1.tasks.tar.gz" -C "$2"
}
case "${1:-}" in
  "") { ls -1 $dir/*.db 2>/dev/null || true; } | sort -r | xargs -rn1 basename -s .db; echo "restore.sh --test [backup] checks one, restore.sh <backup> puts it back";;
  --test) n=$(name "${2:-}"); t=$(mktemp -d); trap 'rm -rf "$t"' EXIT; collect "$n" "$t"; echo "$n is good: $(check "$t")";;
  -*) sed -n 2,5p "$0"; exit 1;;
  *) n=$(name "$1"); t=$(mktemp -d -p data); trap 'rm -rf "$t"' EXIT; collect "$n" "$t"; has=$(check "$t")      # everything is checked before anything changes
     was=0; scripts/gateway.sh running && was=1
     scripts/gateway.sh stop
     db=$(sed -n 's/^LLM_DB_URL=//p' .env 2>/dev/null || true)
     now=""; if [ -f data/accounts.db ] || [ -n "$db" ]; then scripts/backup.sh; now=$(ls -1 $dir/*.db | sort | tail -1 | xargs basename -s .db); fi
     if [ -n "$db" ]; then .venv/bin/python gateway/dbtool.py _restore "$t/accounts.db"      # into PostgreSQL: all or nothing
     else rm -f data/accounts.db-wal data/accounts.db-shm; mv "$t/accounts.db" data/accounts.db; fi
     if [ -f "$t/config.json" ]; then mv "$t/config.json" data/config.json; else rm -f data/config.json; fi
     if [ -d "$t/tasks" ]; then rm -rf tasks; mv "$t/tasks" tasks; fi
     echo "restored $n: $has"; [ -z "$now" ] || echo "as it was before: scripts/restore.sh $now"
     [ $was = 0 ] || scripts/gateway.sh start;;
esac

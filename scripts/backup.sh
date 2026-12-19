#!/usr/bin/env bash
# backup.sh: accounts, chats, jobs, log and settings to data/backups/ (the newest 14 are kept). Safe while the server runs.
# Not included: .env, the key files and the models. A copy on this disk does not protect against losing the disk.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077; mkdir -p data/backups; t=$(date +%F_%H%M%S)
.venv/bin/python gateway/dbtool.py _backup "data/backups/$t.db"      # always one SQLite file, also from PostgreSQL
[ ! -f data/config.json ] || cp data/config.json "data/backups/$t.config.json"
[ ! -d tasks ] || tar czf "data/backups/$t.tasks.tar.gz" tasks
ls -1 data/backups/*.db | sort | head -n -14 | while read -r f; do rm -f "${f%.db}".*; done
echo "saved data/backups/$t.*"

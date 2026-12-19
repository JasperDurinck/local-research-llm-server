#!/usr/bin/env bash
# db.sh status           which database is used, and is it safe
# db.sh create           a PostgreSQL of its own in data/postgres: no network, only this program can reach it. Then move everything into it
# db.sh use URL          use a PostgreSQL that runs already, and move everything into it (postgresql://user:password@host/database?sslmode=verify-full)
# db.sh sql              what its manager has to run first: a user without special rights, and an empty database
# db.sh test URL         can this database be used?
# db.sh back             move everything back to SQLite
# db.sh start | stop     the database of "create"; gateway.sh start does it by itself
# Moving stops the server for a moment, makes a backup first, counts everything afterwards, and leaves the old database as it was.
set -euo pipefail
. "$(dirname "$0")/common.sh"
exec "$PY" "$ROOT/gateway/dbtool.py" "$@"
